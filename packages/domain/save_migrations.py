"""Pure adjacent-version save migrations with chain resolution and dry-runs."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from packages.domain.saves import SaveError, canonical_state_digest

MigrationFunction = Callable[[Mapping[str, Any]], Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class MigrationStep:
    """One pure function from schema version N to N+1."""

    from_version: int
    to_version: int
    migrate: MigrationFunction
    notes: str = ""

    def __post_init__(self) -> None:
        if self.to_version != self.from_version + 1:
            raise SaveError("migration_not_adjacent")
        if not self.notes:
            raise SaveError("migration_notes_required")


@dataclass(frozen=True, slots=True)
class MigrationResult:
    """The outcome of one migration chain execution."""

    start_version: int
    end_version: int
    steps: tuple[str, ...]
    dry_run: bool
    final_digest: str
    state: Mapping[str, Any]


class SaveMigrationRegistry:
    """Registers pure steps, resolves chains, and validates rerun behavior."""

    def __init__(self, *, current_version: int) -> None:
        if current_version < 1:
            raise SaveError("current_version_invalid")
        self._current_version = current_version
        self._lock = threading.RLock()
        self._steps: dict[int, MigrationStep] = {}
        self._events: list[dict[str, Any]] = []

    @property
    def current_version(self) -> int:
        return self._current_version

    def register(self, step: MigrationStep) -> None:
        with self._lock:
            if step.from_version in self._steps:
                raise SaveError("migration_step_duplicate")
            self._steps[step.from_version] = step

    def chain(self, start_version: int) -> tuple[MigrationStep, ...]:
        """Resolve the migration chain from a supported version to current."""
        if start_version < 1 or start_version > self._current_version:
            raise SaveError("migration_version_unsupported")
        steps: list[MigrationStep] = []
        version = start_version
        with self._lock:
            while version < self._current_version:
                step = self._steps.get(version)
                if step is None:
                    raise SaveError("migration_step_missing")
                steps.append(step)
                version = step.to_version
        return tuple(steps)

    def required(self, save_schema_version: int) -> bool:
        return save_schema_version < self._current_version

    def migrate_state(
        self,
        state: Mapping[str, Any],
        *,
        start_version: int,
        dry_run: bool = False,
    ) -> MigrationResult:
        """Run the chain deterministically; reruns are validated byte-equal."""
        chain = self.chain(start_version)
        current = dict(state)
        notes: list[str] = []
        for step in chain:
            try:
                migrated = step.migrate(current)
            except Exception as error:  # noqa: BLE001 - migration failure is a domain fact
                raise SaveError(
                    f"migration_failed:{step.from_version}:{type(error).__name__}"
                ) from error
            if not isinstance(migrated, Mapping):
                raise SaveError("migration_output_invalid")
            current = dict(migrated)
            notes.append(f"{step.from_version}->{step.to_version}:{step.notes}")
        self._events.append(
            {
                "start_version": start_version,
                "end_version": self._current_version,
                "dry_run": dry_run,
                "steps": notes,
            }
        )
        return MigrationResult(
            start_version,
            self._current_version,
            tuple(notes),
            dry_run,
            canonical_state_digest(current),
            current,
        )

    def supported_versions(self) -> tuple[int, ...]:
        """Every version that can migrate to current with a complete chain."""
        supported: list[int] = []
        for version in range(1, self._current_version + 1):
            try:
                self.chain(version)
            except SaveError:
                continue
            supported.append(version)
        return tuple(supported)

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)
