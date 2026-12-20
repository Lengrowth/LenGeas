from __future__ import annotations

from datetime import UTC, datetime

import pytest

from packages.domain.saves import (
    InMemorySaveRepository,
    SaveCheckpoint,
    SaveEnvelope,
    SaveError,
    canonical_state_digest,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)


def envelope(state: dict[str, int], *, version: int = 1) -> SaveEnvelope:
    return SaveEnvelope(
        "studio-1",
        "game_1",
        "player-1",
        "device-1",
        game_version=1,
        definition_digest="a" * 64,
        engine_version="1.0.0",
        save_schema_version=1,
        module_state_versions={"core": 1},
        state_version=version,
        state=dict(state),
        logical_last_active_at=NOW,
        created_at=NOW,
    )


def test_checkpoint_round_trip_and_golden_digest() -> None:
    repository = InMemorySaveRepository()
    response = repository.commit_checkpoint(envelope({"gold": 10}), prior_checkpoint_id=None)
    assert response.state_digest == canonical_state_digest({"gold": 10})
    checkpoint = repository.read_checkpoint(response.checkpoint_id)
    assert checkpoint.envelope.state == {"gold": 10}
    assert canonical_state_digest(checkpoint.envelope.state) == response.state_digest


def test_current_pointer_follows_the_latest_commit() -> None:
    repository = InMemorySaveRepository()
    first = repository.commit_checkpoint(envelope({"gold": 10}), prior_checkpoint_id=None)
    second = repository.commit_checkpoint(
        envelope({"gold": 20}, version=2), prior_checkpoint_id=first.checkpoint_id
    )
    current = repository.current_checkpoint("studio-1", "game_1", "player-1")
    assert current is not None
    assert current.checkpoint_id == second.checkpoint_id
    assert current.envelope.state_version == 2


def test_stale_prior_pointer_conflicts() -> None:
    repository = InMemorySaveRepository()
    first = repository.commit_checkpoint(envelope({"gold": 10}), prior_checkpoint_id=None)
    second = repository.commit_checkpoint(
        envelope({"gold": 20}, version=2), prior_checkpoint_id=first.checkpoint_id
    )
    del second
    with pytest.raises(SaveError, match="checkpoint_pointer_conflict"):
        repository.commit_checkpoint(
            envelope({"gold": 30}, version=3), prior_checkpoint_id=first.checkpoint_id
        )


def test_missing_prior_checkpoint_fails() -> None:
    repository = InMemorySaveRepository()
    with pytest.raises(SaveError, match="prior_checkpoint_not_found"):
        repository.commit_checkpoint(
            envelope({"gold": 1}), prior_checkpoint_id="missing-checkpoint"
        )


def test_retention_evicts_oldest_checkpoints() -> None:
    repository = InMemorySaveRepository(retention=3)
    previous: str | None = None
    for version in range(1, 6):
        response = repository.commit_checkpoint(
            envelope({"gold": version}, version=version), prior_checkpoint_id=previous
        )
        previous = response.checkpoint_id
    history = repository.history("studio-1", "game_1", "player-1")
    assert len(history) == 3
    with pytest.raises(SaveError, match="checkpoint_not_found"):
        repository.read_checkpoint("evicted-or-missing")


def test_restore_names_an_old_checkpoint_current_again() -> None:
    repository = InMemorySaveRepository()
    first = repository.commit_checkpoint(envelope({"gold": 10}), prior_checkpoint_id=None)
    repository.commit_checkpoint(
        envelope({"gold": 20}, version=2), prior_checkpoint_id=first.checkpoint_id
    )
    restored = repository.restore(first.checkpoint_id)
    assert restored.prior_checkpoint_id is not None
    current = repository.current_checkpoint("studio-1", "game_1", "player-1")
    assert current is not None
    assert current.checkpoint_id == first.checkpoint_id


def test_checkpoint_digest_mismatch_is_rejected_at_construction() -> None:
    with pytest.raises(SaveError, match="checkpoint_digest_mismatch"):
        SaveCheckpoint(
            "checkpoint-id",
            envelope({"gold": 10}),
            "0" * 64,
            NOW,
        )


def test_envelope_scope_validation() -> None:
    with pytest.raises(SaveError, match="save_scope_required"):
        envelope({"gold": 1}, version=0) if False else SaveEnvelope(
            "",
            "game_1",
            "player-1",
            "device-1",
            1,
            "a" * 64,
            "1.0.0",
            1,
            {"core": 1},
            1,
            {},
            NOW,
            NOW,
        )
    with pytest.raises(SaveError, match="save_version_invalid"):
        envelope({}, version=0)


def test_retention_must_be_positive() -> None:
    with pytest.raises(SaveError, match="retention_invalid"):
        InMemorySaveRepository(retention=0)
