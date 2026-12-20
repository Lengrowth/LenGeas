"""Canonical save envelopes, immutable checkpoints, and retention."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7

MAX_SAVE_BYTES = 8 * 1024 * 1024
MAX_JOURNAL_BYTES = 2 * 1024 * 1024
DEFAULT_RETENTION = 10
PLATFORM_OFFLINE_CAP_DAYS = 30


class SaveError(ValueError):
    """A save or checkpoint operation violated its envelope or pointer contract."""


def canonical_state_digest(state: Mapping[str, Any]) -> str:
    import hashlib
    import json

    encoded = json.dumps(
        state, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class SaveEnvelope:
    """The full save identity per docs/11-saves-offline-sync.md."""

    studio_id: str
    game_id: str
    player_id: str
    device_id: str
    game_version: int
    definition_digest: str
    engine_version: str
    save_schema_version: int
    module_state_versions: Mapping[str, int]
    state_version: int
    state: Mapping[str, Any]
    logical_last_active_at: datetime
    created_at: datetime

    def __post_init__(self) -> None:
        if not all((self.studio_id, self.game_id, self.player_id, self.device_id)):
            raise SaveError("save_scope_required")
        if self.save_schema_version < 1 or self.state_version < 1:
            raise SaveError("save_version_invalid")


@dataclass(frozen=True, slots=True)
class SaveCheckpoint:
    """One immutable server checkpoint; the current pointer names exactly one."""

    checkpoint_id: str
    envelope: SaveEnvelope
    state_digest: str
    created_at: datetime

    def __post_init__(self) -> None:
        if canonical_state_digest(self.envelope.state) != self.state_digest:
            raise SaveError("checkpoint_digest_mismatch")


@dataclass(frozen=True, slots=True)
class SaveCheckpointResponse:
    checkpoint_id: str
    prior_checkpoint_id: str | None
    state_version: int
    state_digest: str
    created_at: datetime


Cipher = Callable[[bytes], bytes]


class InMemorySaveRepository:
    """Thread-safe checkpoint store with retention and a current pointer."""

    def __init__(
        self,
        *,
        retention: int = DEFAULT_RETENTION,
        cipher: Cipher | None = None,
    ) -> None:
        if retention < 1:
            raise SaveError("retention_invalid")
        self._retention = retention
        self._cipher = cipher or (lambda payload: payload)
        self._lock = threading.RLock()
        self._checkpoints: dict[str, SaveCheckpoint] = {}
        self._history: dict[tuple[str, str, str], list[str]] = {}
        self._current: dict[tuple[str, str, str], str] = {}

    @staticmethod
    def _key(envelope: SaveEnvelope) -> tuple[str, str, str]:
        return (envelope.studio_id, envelope.game_id, envelope.player_id)

    def commit_checkpoint(
        self,
        envelope: SaveEnvelope,
        *,
        prior_checkpoint_id: str | None,
    ) -> SaveCheckpointResponse:
        digest = canonical_state_digest(envelope.state)
        checkpoint = SaveCheckpoint(new_uuid7(), envelope, digest, datetime.now(UTC))
        key = self._key(envelope)
        with self._lock:
            if prior_checkpoint_id is not None:
                prior = self._checkpoints.get(prior_checkpoint_id)
                if prior is None:
                    raise SaveError("prior_checkpoint_not_found")
                if self._current.get(key) != prior_checkpoint_id:
                    raise SaveError("checkpoint_pointer_conflict")
            checkpoint_id = checkpoint.checkpoint_id
            self._checkpoints[checkpoint_id] = checkpoint
            history = self._history.setdefault(key, [])
            history.append(checkpoint_id)
            while len(history) > self._retention:
                evicted = history.pop(0)
                self._checkpoints.pop(evicted, None)
            self._current[key] = checkpoint_id
            return SaveCheckpointResponse(
                checkpoint_id,
                prior_checkpoint_id,
                envelope.state_version,
                digest,
                checkpoint.created_at,
            )

    def current_checkpoint(
        self, studio_id: str, game_id: str, player_id: str
    ) -> SaveCheckpoint | None:
        with self._lock:
            checkpoint_id = self._current.get((studio_id, game_id, player_id))
            if checkpoint_id is None:
                return None
            return self._checkpoints[checkpoint_id]

    def read_checkpoint(self, checkpoint_id: str) -> SaveCheckpoint:
        with self._lock:
            checkpoint = self._checkpoints.get(checkpoint_id)
            if checkpoint is None:
                raise SaveError("checkpoint_not_found")
            return checkpoint

    def history(self, studio_id: str, game_id: str, player_id: str) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._history.get((studio_id, game_id, player_id), ()))

    def restore(self, checkpoint_id: str) -> SaveCheckpointResponse:
        """Restore names an old checkpoint current again; history is preserved."""
        with self._lock:
            checkpoint = self._checkpoints.get(checkpoint_id)
            if checkpoint is None:
                raise SaveError("checkpoint_not_found")
            key = self._key(checkpoint.envelope)
            previous = self._current.get(key)
            self._current[key] = checkpoint_id
            return SaveCheckpointResponse(
                checkpoint_id,
                previous,
                checkpoint.envelope.state_version,
                checkpoint.state_digest,
                checkpoint.created_at,
            )
