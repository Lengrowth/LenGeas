from __future__ import annotations

import pytest

from packages.domain.journal import (
    JournalEntry,
    compress_journal,
    entry_signature,
    make_device_signer,
)
from packages.domain.save_migrations import MigrationStep, SaveMigrationRegistry
from packages.domain.saves import (
    InMemorySaveRepository,
    SaveEnvelope,
    canonical_state_digest,
)
from packages.domain.sync import (
    ActionApplier,
    InMemorySyncService,
    SyncError,
    SyncRequest,
)

DEFINITION = "a" * 64
ENGINE = "1.0.0"
NOW = "2026-12-20T12:00:00Z"


def envelope(state: dict[str, int]) -> SaveEnvelope:
    from datetime import UTC, datetime

    return SaveEnvelope(
        "studio-1",
        "game_1",
        "player-1",
        "device-1",
        1,
        DEFINITION,
        ENGINE,
        1,
        {"core": 1},
        1,
        dict(state),
        datetime(2026, 12, 20, tzinfo=UTC),
        datetime(2026, 12, 20, tzinfo=UTC),
    )


def make_applier() -> ActionApplier:
    def apply(state, entry):
        updated = dict(state)
        updated["gold"] = updated.get("gold", 0) + int(entry.payload.get("input", 0))
        return updated

    return apply


def entry(sequence: int, *, result_digest: str = "") -> JournalEntry:
    signer = make_device_signer("device-secret-1")
    state_after = {"gold": sequence}
    digest = result_digest or canonical_state_digest(state_after)
    base = JournalEntry(
        sequence,
        "gather",
        {"input": 1},
        "p" if sequence == 1 else canonical_state_digest({"gold": sequence - 1}),
        digest,
        NOW,
        DEFINITION,
        ENGINE,
        sequence,
    )
    return JournalEntry(
        base.sequence,
        base.action_id,
        base.payload,
        base.prior_digest,
        base.result_digest,
        base.logical_time,
        base.definition_digest,
        base.engine_version,
        base.seed,
        entry_signature(base, signer),
    )


def service(repository: InMemorySaveRepository, *, applier: ActionApplier | None = None):
    migrations = SaveMigrationRegistry(current_version=1)
    return InMemorySyncService(
        checkpoint_reader=repository.read_checkpoint,
        migration_registry=migrations,
        device_verifier=lambda entry: entry.action_id != "forged",
        action_applier=applier or make_applier(),
    )


def request_for(
    checkpoint_id: str,
    entries,
    *,
    sequence: int = 0,
    digest: str = "",
    device_id: str = "device-1",
) -> SyncRequest:
    return SyncRequest(
        "studio-1",
        "game_1",
        "player-1",
        device_id,
        checkpoint_id,
        1,
        digest or canonical_state_digest({"gold": 0}),
        sequence,
        compress_journal(tuple(entries)),
        DEFINITION,
        ENGINE,
        1,
    )


def test_preview_never_changes_state_or_creates_checkpoints() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope({"gold": 0}), prior_checkpoint_id=None)
    sync = service(repository)
    response = sync.preview(request_for(checkpoint.checkpoint_id, [entry(1)]))
    assert response.rejected_actions == ()
    assert (
        repository.current_checkpoint("studio-1", "game_1", "player-1").checkpoint_id
        == checkpoint.checkpoint_id
    )


def test_commit_is_idempotent_per_key() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope({"gold": 0}), prior_checkpoint_id=None)
    sync = service(repository)
    request = request_for(checkpoint.checkpoint_id, [entry(1)])
    first = sync.commit(request, idempotency_key="sync-key-1")
    second = sync.commit(request, idempotency_key="sync-key-1")
    assert first == second


def test_divergent_result_digest_is_rejected_and_quarantined() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope({"gold": 0}), prior_checkpoint_id=None)
    sync = service(repository)
    divergent = entry(1, result_digest="f" * 64)
    response = sync.commit(request_for(checkpoint.checkpoint_id, [divergent]), idempotency_key="k")
    assert response.rejected_actions[0].startswith("value_divergence")
    assert response.quarantine_reference
    assert response.support_reference
    assert response.status == "quarantined"


def test_non_commutative_actions_return_rebase() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope({"gold": 0}), prior_checkpoint_id=None)
    sync = service(repository)
    rebase = JournalEntry(
        1,
        "trade_offer",
        {"peer": "other"},
        "p",
        "r",
        NOW,
        DEFINITION,
        ENGINE,
        1,
        "sig",
    )
    response = sync.commit(request_for(checkpoint.checkpoint_id, [rebase]), idempotency_key="k")
    assert any("non_commutative_rebase" in code for code in response.rejected_actions)


def test_stale_checkpoint_digest_fails_closed() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope({"gold": 0}), prior_checkpoint_id=None)
    sync = service(repository)
    with pytest.raises(SyncError, match="state_digest_mismatch"):
        sync.preview(request_for(checkpoint.checkpoint_id, [], digest="0" * 64))


def test_missing_checkpoint_fails_closed() -> None:
    sync = service(InMemorySaveRepository())
    with pytest.raises(SyncError, match="checkpoint_not_found"):
        sync.preview(request_for("missing", []))


def test_migration_requirement_is_reported() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope({"gold": 0}), prior_checkpoint_id=None)
    migrations = SaveMigrationRegistry(current_version=2)
    migrations.register(MigrationStep(1, 2, lambda state: state, "noop"))
    sync = InMemorySyncService(
        checkpoint_reader=repository.read_checkpoint,
        migration_registry=migrations,
        device_verifier=lambda entry: True,
        action_applier=make_applier(),
    )
    request = SyncRequest(
        "studio-1",
        "game_1",
        "player-1",
        "device-1",
        checkpoint.checkpoint_id,
        1,
        canonical_state_digest({"gold": 0}),
        0,
        compress_journal(()),
        DEFINITION,
        ENGINE,
        1,
    )
    response = sync.preview(request)
    assert response.migration_required is True


def test_two_devices_sync_independently() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope({"gold": 0}), prior_checkpoint_id=None)
    sync = service(repository)
    first = sync.commit(
        request_for(checkpoint.checkpoint_id, [entry(1)], device_id="device-1"),
        idempotency_key="d1",
    )
    second = sync.commit(
        request_for(checkpoint.checkpoint_id, [entry(1)], device_id="device-2"),
        idempotency_key="d2",
    )
    assert first.accepted_sequence == 1
    assert second.accepted_sequence == 1
    assert sync.events()
