"""Replay synchronization with previews, idempotent commits, and rebase."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7
from packages.domain.journal import (
    JournalEntry,
    decompress_journal,
    validate_journal,
)
from packages.domain.save_migrations import SaveMigrationRegistry
from packages.domain.saves import (
    SaveCheckpoint,
    SaveError,
    canonical_state_digest,
)

ActionApplier = Callable[[Mapping[str, Any], JournalEntry], Mapping[str, Any]]
ConflictPolicy = Callable[[str], str]

VALUE_DOMAINS = frozenset({"economy", "inventory", "entitlements", "purchases"})
PREFERENCE_DOMAINS = frozenset({"cosmetic", "preferences"})
NON_COMMUTATIVE_ACTIONS = frozenset({"trade_offer", "branch_select"})


class SyncError(ValueError):
    """A sync request violated its checkpoint, journal, or idempotency contract."""


@dataclass(frozen=True, slots=True)
class SyncRequest:
    """The client sync request per the protocol requirements."""

    studio_id: str
    game_id: str
    player_id: str
    device_id: str
    checkpoint_id: str
    state_version: int
    state_digest: str
    device_sequence: int
    journal_blob: bytes
    definition_digest: str
    engine_version: str
    save_schema_version: int
    diagnostics: Mapping[str, Any] = frozenset()  # type: ignore[assignment]


@dataclass(frozen=True, slots=True)
class SyncResponse:
    """The full sync response envelope."""

    accepted_sequence: int
    new_checkpoint_id: str
    state_version: int
    state_patch: Mapping[str, Any]
    state_digest: str
    rejected_actions: tuple[str, ...]
    migration_required: bool
    quarantine_reference: str
    support_reference: str
    server_time: datetime
    status: str


@dataclass(frozen=True, slots=True)
class SyncOutcome:
    """Internal per-entry replay result feeding the response."""

    entry: JournalEntry
    accepted: bool
    code: str


class InMemorySyncService:
    """Preview is pure; commit is idempotent and atomic per key."""

    def __init__(
        self,
        *,
        checkpoint_reader: Callable[[str], SaveCheckpoint | None],
        migration_registry: SaveMigrationRegistry,
        device_verifier: Callable[[JournalEntry], bool],
        action_applier: ActionApplier,
        conflict_policy: ConflictPolicy | None = None,
    ) -> None:
        self._checkpoint_reader = checkpoint_reader
        self._migrations = migration_registry
        self._device_verifier = device_verifier
        self._action_applier = action_applier
        self._conflict_policy = conflict_policy or (lambda action_id: "replay")
        self._lock = threading.RLock()
        self._commits: dict[str, SyncResponse] = {}
        self._accepted: dict[tuple[str, str], int] = {}
        self._events: list[dict[str, Any]] = []

    def preview(self, request: SyncRequest) -> SyncResponse:
        """Validate and replay without any mutation."""
        with self._lock:
            return self._execute(request, commit=False)

    def commit(self, request: SyncRequest, *, idempotency_key: str) -> SyncResponse:
        """Replay and record; the same key returns the same response."""
        if not idempotency_key:
            raise SyncError("idempotency_key_required")
        with self._lock:
            fingerprint = hashlib.sha256(
                f"{request.studio_id}:{request.game_id}:{request.player_id}:{idempotency_key}".encode()
            ).hexdigest()
            previous = self._commits.get(fingerprint)
            if previous is not None:
                return previous
            response = self._execute(request, commit=True)
            self._commits[fingerprint] = response
            accepted_key = (request.player_id, request.device_id)
            if response.accepted_sequence > self._accepted.get(accepted_key, 0):
                self._accepted[accepted_key] = response.accepted_sequence
            self._events.append(
                {
                    "event_id": new_uuid7(),
                    "type": "sync.committed.v1",
                    "player_id": request.player_id,
                    "device_id": request.device_id,
                    "accepted_sequence": response.accepted_sequence,
                    "status": response.status,
                    "occurred_at": datetime.now(UTC),
                }
            )
            return response

    def _execute(self, request: SyncRequest, *, commit: bool) -> SyncResponse:
        try:
            checkpoint = self._checkpoint_reader(request.checkpoint_id)
        except SaveError as error:
            raise SyncError(str(error)) from error
        if checkpoint is None:
            raise SyncError("checkpoint_not_found")
        if canonical_state_digest(checkpoint.envelope.state) != request.state_digest:
            raise SyncError("state_digest_mismatch")
        accepted_key = (request.player_id, request.device_id)
        with self._lock:
            last_accepted = self._accepted.get(accepted_key, 0)
        if request.device_sequence < last_accepted:
            raise SyncError("device_sequence_stale")
        entries = decompress_journal(request.journal_blob)
        rejections = validate_journal(
            entries,
            expected_start_sequence=request.device_sequence + 1,
            device_verifier=self._device_verifier,
            expected_definition_digest=request.definition_digest,
            expected_engine_version=request.engine_version,
        )
        state = dict(checkpoint.envelope.state)
        accepted = 0
        rejected: list[str] = list(rejections)
        quarantine = ""
        status = "accepted"
        for entry in entries:
            outcome = self._replay_one(state, entry, request)
            if outcome.accepted:
                state = dict(self._action_applier(state, entry))
                accepted = entry.sequence
            else:
                if outcome.code.startswith("value_divergence"):
                    quarantine = f"q-{new_uuid7()[:8]}"
                    status = "quarantined"
                rejected.append(f"{outcome.code}:{entry.sequence}")
        migration_required = self._migrations.required(request.save_schema_version)
        digest = canonical_state_digest(state)
        return SyncResponse(
            accepted_sequence=accepted,
            new_checkpoint_id=checkpoint.checkpoint_id if not commit else f"cp-{new_uuid7()[:8]}",
            state_version=request.state_version
            + len([entry for entry in entries if str(entry.sequence) not in "".join(rejected)]),
            state_patch=state,
            state_digest=digest,
            rejected_actions=tuple(rejected),
            migration_required=migration_required,
            quarantine_reference=quarantine,
            support_reference=f"sup-{new_uuid7()[:8]}" if rejected else "",
            server_time=datetime.now(UTC),
            status=status,
        )

    def _replay_one(
        self, state: Mapping[str, Any], entry: JournalEntry, request: SyncRequest
    ) -> SyncOutcome:
        policy = self._conflict_policy(entry.action_id)
        if policy == "latest_valid":
            return SyncOutcome(entry, True, "")
        if policy == "player_choice":
            return SyncOutcome(entry, False, "branch_choice_required")
        if entry.action_id in NON_COMMUTATIVE_ACTIONS:
            return SyncOutcome(entry, False, "non_commutative_rebase")
        replayed = self._action_applier(dict(state), entry)
        if canonical_state_digest(replayed) != entry.result_digest:
            return SyncOutcome(entry, False, "value_divergence")
        return SyncOutcome(entry, True, "")

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)
