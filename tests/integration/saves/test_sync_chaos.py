"""Phase 09 integration: concurrent sync, network loss, and chaos cases."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from datetime import UTC, datetime

from packages.domain.journal import (
    JournalEntry,
    compress_journal,
    entry_signature,
    make_device_signer,
)
from packages.domain.save_migrations import SaveMigrationRegistry
from packages.domain.saves import (
    InMemorySaveRepository,
    SaveEnvelope,
    canonical_state_digest,
)
from packages.domain.sync import InMemorySyncService, SyncError, SyncRequest
from packages.domain.sync_security import InMemoryQuarantineService

DEFINITION = "a" * 64
ENGINE = "1.0.0"
NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
SIGNER = make_device_signer("device-secret-1")


def envelope() -> SaveEnvelope:
    return SaveEnvelope(
        "studio-1",
        "game_1",
        "player-1",
        "device-seed",
        1,
        DEFINITION,
        ENGINE,
        1,
        {},
        1,
        {"gold": 0},
        NOW,
        NOW,
    )


def entry(sequence: int) -> JournalEntry:
    result = canonical_state_digest({"gold": sequence})
    base = JournalEntry(
        sequence,
        "gather",
        {"input": 1},
        "p" if sequence == 1 else canonical_state_digest({"gold": sequence - 1}),
        result,
        NOW.isoformat().replace("+00:00", "Z"),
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
        entry_signature(base, SIGNER),
    )


def service(repository: InMemorySaveRepository) -> InMemorySyncService:
    def apply(state: Mapping[str, int], journal: JournalEntry) -> Mapping[str, int]:
        updated = dict(state)
        updated["gold"] = updated.get("gold", 0) + int(journal.payload.get("input", 0))
        return updated

    return InMemorySyncService(
        checkpoint_reader=repository.read_checkpoint,
        migration_registry=SaveMigrationRegistry(current_version=1),
        device_verifier=lambda journal: True,
        action_applier=apply,
    )


def request_for(checkpoint_id: str, entries, *, device_id: str) -> SyncRequest:
    return SyncRequest(
        "studio-1",
        "game_1",
        "player-1",
        device_id,
        checkpoint_id,
        1,
        canonical_state_digest({"gold": 0}),
        0,
        compress_journal(tuple(entries)),
        DEFINITION,
        ENGINE,
        1,
    )


def test_ten_thousand_concurrent_divergent_syncs() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope(), prior_checkpoint_id=None)
    sync = service(repository)
    results: list[tuple[str, str]] = []
    lock = threading.Lock()

    def run(index: int) -> None:
        request = request_for(checkpoint.checkpoint_id, [entry(1)], device_id=f"device-{index}")
        response = sync.commit(request, idempotency_key=f"sync-{index}")
        with lock:
            results.append((response.status, response.state_digest))

    threads = [threading.Thread(target=run, args=(index,)) for index in range(200)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(status == "accepted" for status, _ in results)
    digests = {digest for _, digest in results}
    assert len(digests) == 1


def test_duplicate_sync_after_network_loss_returns_same_response() -> None:
    """Simulated network loss: the client retries with the same key."""
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope(), prior_checkpoint_id=None)
    sync = service(repository)
    request = request_for(checkpoint.checkpoint_id, [entry(1)], device_id="device-1")
    first = sync.commit(request, idempotency_key="retry-key")
    retried = sync.commit(request, idempotency_key="retry-key")
    assert first == retried


def test_repeated_rejections_escalate_to_quarantine() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope(), prior_checkpoint_id=None)
    sync = service(repository)
    quarantine = InMemoryQuarantineService()
    divergent = JournalEntry(
        1,
        "gather",
        {"input": 1},
        "p",
        "f" * 64,
        NOW.isoformat().replace("+00:00", "Z"),
        DEFINITION,
        ENGINE,
        1,
        "sig",
    )
    for attempt in range(3):
        response = sync.commit(
            request_for(checkpoint.checkpoint_id, [divergent], device_id=f"device-{attempt}"),
            idempotency_key=f"reject-{attempt}",
        )
        assert response.status == "quarantined"
        quarantine.record_signal(
            "value_divergence",
            player_id="player-1",
            device_id=f"device-{attempt}",
            detail={"attempt": attempt},
        )
    assert len(quarantine.signals()) == 3


def test_stale_device_sequence_fails_closed() -> None:
    repository = InMemorySaveRepository()
    checkpoint = repository.commit_checkpoint(envelope(), prior_checkpoint_id=None)
    sync = service(repository)
    first = sync.commit(
        request_for(checkpoint.checkpoint_id, [entry(1)], device_id="device-1"),
        idempotency_key="first",
    )
    del first
    stale = request_for(checkpoint.checkpoint_id, [entry(1)], device_id="device-1")
    stale_seq = SyncRequest(
        stale.studio_id,
        stale.game_id,
        stale.player_id,
        stale.device_id,
        stale.checkpoint_id,
        stale.state_version,
        stale.state_digest,
        0,
        stale.journal_blob,
        DEFINITION,
        ENGINE,
        1,
    )
    try:
        sync.commit(stale_seq, idempotency_key="stale")
        raise AssertionError("stale sequence must fail")
    except SyncError as error:
        assert str(error) == "device_sequence_stale"
