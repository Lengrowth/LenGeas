"""Integration: hourly partitions, late events, and batch idempotency."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from packages.domain.analytics import (
    AnalyticsBatch,
    AnalyticsIngestor,
    InMemoryAnalyticsStore,
    InMemoryEventDedupe,
    PartitionPublisher,
    load_analytics_catalog,
    read_partition,
)

NOW = datetime(2026, 12, 21, 21, 0, 0, tzinfo=UTC)
CATALOG = load_analytics_catalog()
SECRET = b"integration-secret"


def build() -> tuple[AnalyticsIngestor, AnalyticsBatch, InMemoryAnalyticsStore, PartitionPublisher]:
    worker = AnalyticsIngestor(
        CATALOG,
        InMemoryEventDedupe(),
        secret_provider=lambda: SECRET,
    )
    return (
        worker,
        AnalyticsBatch(),
        InMemoryAnalyticsStore(),
        None,  # type: ignore[return-value] # replaced by caller
    )


def make_publisher(store: InMemoryAnalyticsStore) -> PartitionPublisher:
    return PartitionPublisher(store, environment="development")


def raw(
    event_id: str, *, occurred_at: datetime = NOW, event: str = "quest_event"
) -> dict[str, object]:
    return {
        "event_id": event_id,
        "event": event,
        "environment": "development",
        "game_id": "game_1",
        "player_id": "player-1",
        "occurred_at": occurred_at,
        "source": "client",
        "payload": {"quest_id": "quest_intro", "status": "started"},
    }


def test_events_partition_by_occurrence_hour_not_ingestion_time() -> None:
    worker, batch, store, _ = build()
    publisher = make_publisher(store)
    late_by_hours = raw(
        "evt-late",
        occurred_at=NOW - timedelta(hours=6),
    )
    on_time = raw("evt-on-time")
    batch.ingest(worker, [late_by_hours, on_time])
    manifests = publisher.publish(batch.flush())
    assert len(manifests) == 2
    keys = [manifest.object_key for manifest in manifests]
    assert any("/15/" in key for key in keys), keys
    assert any("/21/" in key for key in keys), keys


def test_batches_reconcile_with_their_partitions() -> None:
    worker, batch, store, _ = build()
    publisher = make_publisher(store)
    accepted = batch.ingest(worker, [raw(f"evt-{index}") for index in range(12)])
    assert len(accepted.accepted) == 12
    manifests = publisher.publish(batch.flush())
    total_rows = sum(manifest.row_count for manifest in manifests)
    assert total_rows == 12
    for manifest in manifests:
        rows = read_partition(store, manifest.object_key)
        assert len(rows) == manifest.row_count
        for row in rows:
            assert row["event_id"]
            assert row["trusted"] is False
            assert len(row["player_pseudonym"]) == 64


def test_replayed_batches_write_identical_content_addressed_partitions() -> None:
    worker, batch, store, _ = build()
    publisher = make_publisher(store)
    events = [raw(f"evt-{index}") for index in range(4)]
    batch.ingest(worker, events)
    first = publisher.publish(batch.flush())
    # A retried batch run (dedupe fresh, e.g. a different environment run of
    # the same input) produces byte-identical partitions and the same keys.
    worker_b = AnalyticsIngestor(CATALOG, InMemoryEventDedupe(), secret_provider=lambda: SECRET)
    batch_b = AnalyticsBatch()
    batch_b.ingest(worker_b, events)
    second = make_publisher(store).publish(batch_b.flush())
    assert [m.object_key for m in first] == [m.object_key for m in second]
    assert [m.digest for m in first] == [m.digest for m in second]
    # Same batch idempotency through the catalog task contract: duplicates
    # are rejected, no new partitions appear.
    replayed = batch.ingest(worker, events)
    assert len(replayed.accepted) == 0
    assert len(replayed.rejected) == 4
    assert all(r.reason == "analytics_duplicate_event" for r in replayed.rejected)


def test_partition_prefix_listing_supports_pruning() -> None:
    worker, batch, store, _ = build()
    publisher = make_publisher(store)
    events = [
        raw(f"evt-{hour}-{index}", occurred_at=NOW.replace(hour=hour))
        for hour in (19, 20, 21)
        for index in range(2)
    ]
    batch.ingest(worker, events)
    publisher.publish(batch.flush())
    hour_20 = store.keys("development/game_1/2026-12-21/20/")
    assert len(hour_20) == 1
    all_hours = store.keys("development/game_1/2026-12-21/")
    assert len(all_hours) == 3
    other_game = store.keys("development/other_game/2026-12-21/")
    assert other_game == ()
