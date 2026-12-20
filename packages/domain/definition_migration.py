"""Session definition pinning, between-session migration, and rollback guards."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7
from packages.domain.registry import ActorRef, RegistryError

MIGRATION_STATUSES = frozenset({"pending", "migrated", "blocked", "quarantined"})


class MigrationError(ValueError):
    """A pinning or migration operation violated its compatibility contract."""


@dataclass(frozen=True, slots=True)
class PlayerPin:
    """A player's pinned definition digest recorded in their game profile."""

    game_id: str
    player_id: str
    version: int
    bundle_digest: str
    pinned_at: datetime

    def __post_init__(self) -> None:
        if not self.game_id or not self.player_id or self.version < 1:
            raise MigrationError("pin_scope_required")


@dataclass(frozen=True, slots=True)
class MigrationResult:
    """One player's between-session migration outcome."""

    player_id: str
    status: str
    from_version: int
    to_version: int
    detail: str = ""

    def __post_init__(self) -> None:
        if self.status not in MIGRATION_STATUSES:
            raise MigrationError("invalid_migration_status")


@dataclass(frozen=True, slots=True)
class CompatibilityCheck:
    """Whether a target definition accepts a player's current save state."""

    accepted: bool
    reason: str


def check_compatibility(
    *,
    target_version: int,
    target_save_schema: int,
    target_engine_range: str,
    current_version: int,
    current_save_schema: int,
    current_engine: str,
) -> CompatibilityCheck:
    """A target accepts a player only when saves, engine, and ancestry allow it."""
    if target_version < current_version:
        return CompatibilityCheck(False, "definition_rollback_incompatible")
    if target_save_schema < current_save_schema:
        return CompatibilityCheck(False, "save_schema_incompatible")
    if not _engine_accepts(target_engine_range, current_engine):
        return CompatibilityCheck(False, "engine_range_incompatible")
    return CompatibilityCheck(True, "compatible")


CARET = chr(94)
TILDE = chr(126)


def _engine_accepts(engine_range: str, engine: str) -> bool:
    current = _parse(engine)
    if current is None:
        return False
    lowered = engine_range.strip()
    if lowered.startswith(CARET):
        base = _parse(lowered[1:])
        return base is not None and current[0] == base[0] and current >= base
    if lowered.startswith(TILDE):
        base = _parse(lowered[1:])
        return (
            base is not None and current[0] == base[0] and current[1] == base[1] and current >= base
        )
    exact = _parse(lowered)
    return exact is not None and current == exact


def _parse(version: str) -> tuple[int, ...] | None:
    try:
        parts = tuple(int(item) for item in version.split("."))
    except ValueError:
        return None
    return parts if 1 <= len(parts) <= 3 else None


class InMemoryMigrationService:
    """Pins sessions, migrates players between sessions, and guards rollbacks."""

    def __init__(self, definitions: Any) -> None:
        self._definitions = definitions
        self._lock = threading.RLock()
        self._pins: dict[tuple[str, str], PlayerPin] = {}
        self._migrations: dict[str, MigrationResult] = {}
        self._events: list[dict[str, Any]] = []

    def pin_session(
        self,
        game_id: str,
        player_id: str,
        channel_reader: Any,
        *,
        now: datetime | None = None,
    ) -> PlayerPin:
        """Pin the channel's published definition for a session's lifetime."""
        clock = now or datetime.now(UTC)
        channel = channel_reader(game_id)
        if channel.current_version is None:
            raise MigrationError("channel_empty")
        try:
            version = self._definitions.read_version(game_id, channel.current_version)
        except RegistryError as error:
            raise MigrationError("channel_version_unreadable") from error
        pin = PlayerPin(game_id, player_id, version.version, version.bundle_digest, clock)
        with self._lock:
            self._pins[(game_id, player_id)] = pin
            self._events.append(
                {
                    "event_id": new_uuid7(),
                    "type": "definition.pinned.v1",
                    "game_id": game_id,
                    "player_id": player_id,
                    "version": version.version,
                    "occurred_at": clock,
                }
            )
        return pin

    def pin(self, game_id: str, player_id: str) -> PlayerPin | None:
        with self._lock:
            return self._pins.get((game_id, player_id))

    def migrate_player(
        self,
        game_id: str,
        player_id: str,
        target_version: int,
        *,
        current_save_schema: int,
        current_engine: str,
        actor: ActorRef,
        reason: str,
        now: datetime | None = None,
    ) -> MigrationResult:
        """Migrate one player between sessions; the action is idempotent per pair."""
        clock = now or datetime.now(UTC)
        if not reason:
            raise MigrationError("migration_reason_required")
        try:
            target = self._definitions.read_version(game_id, target_version)
        except RegistryError as error:
            raise MigrationError("target_version_not_found") from error
        with self._lock:
            current = self._pins.get((game_id, player_id))
            current_version = current.version if current else 1
            key = hashlib.sha256(f"{game_id}:{player_id}:{target_version}".encode()).hexdigest()
            previous = self._migrations.get(key)
            if previous is not None:
                return previous
            check = check_compatibility(
                target_version=target_version,
                target_save_schema=_schema_of(target),
                target_engine_range=target.engine_range,
                current_version=current_version,
                current_save_schema=current_save_schema,
                current_engine=current_engine,
            )
            if not check.accepted:
                result = MigrationResult(
                    player_id, "blocked", current_version, target_version, check.reason
                )
            else:
                result = MigrationResult(player_id, "migrated", current_version, target_version)
                self._pins[(game_id, player_id)] = replace(
                    current or PlayerPin(game_id, player_id, 1, "", clock),
                    version=target_version,
                    bundle_digest=target.bundle_digest,
                    pinned_at=clock,
                )
            self._migrations[key] = result
            self._events.append(
                {
                    "event_id": new_uuid7(),
                    "type": f"definition.player_migrated.{result.status}.v1",
                    "game_id": game_id,
                    "player_id": player_id,
                    "actor": actor.actor_id,
                    "reason": reason,
                    "from_version": current_version,
                    "to_version": target_version,
                    "occurred_at": clock,
                }
            )
            return result

    def migration_status(self, game_id: str, player_id: str) -> tuple[MigrationResult, ...]:
        with self._lock:
            return tuple(
                result for key, result in self._migrations.items() if result.player_id == player_id
            )

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)


def _schema_of(version: Any) -> int:
    return int(getattr(version, "save_schema_version", 1) or 1)
