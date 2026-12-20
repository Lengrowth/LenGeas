"""E2E: broker business events flow into analytics partitions."""

from __future__ import annotations

from datetime import UTC, datetime

from packages.domain.analytics import (
    AnalyticsIngestor,
    InMemoryAnalyticsStore,
    InMemoryEventDedupe,
    PartitionPublisher,
    load_analytics_catalog,
    read_partition,
)
from packages.domain.outbox import (
    InMemoryEventBroker,
    InMemoryOutboxStore,
    OutboxPublisher,
    commit_actions,
)

NOW = datetime(2026, 12, 21, 22, 0, 0, tzinfo=UTC)
DIGEST = "a" * 64
ANALYTICS_CATALOG = load_analytics_catalog()


def test_e2e_business_events_publish_ingest_and_partition() -> None:
    outbox = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    holder = {"now": NOW}
    publisher = OutboxPublisher(outbox, broker, clock=lambda: holder["now"])
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id="corr-analytics",
        events=[
            ("quest.started.v1", {"quest_id": "quest_intro", "definition_digest": DIGEST}),
            (
                "quest.objective_completed.v1",
                {
                    "quest_id": "quest_intro",
                    "objective_id": "obj_1",
                    "definition_digest": DIGEST,
                },
            ),
            ("quest.completed.v1", {"quest_id": "quest_intro", "definition_digest": DIGEST}),
            (
                "economy.action_committed.v1",
                {
                    "transaction_id": "txn-1",
                    "receipt_id": "rcpt-1",
                    "studio_id": "studio-1",
                    "game_id": "game_1",
                    "player_id": "player-1",
                    "status": "committed",
                },
            ),
        ],
        occurred_at=NOW,
        store=outbox,
    )
    del created
    assert publisher.publish_pending().published == 4

    ingestor = AnalyticsIngestor(
        ANALYTICS_CATALOG,
        InMemoryEventDedupe(),
        secret_provider=lambda: b"e2e-secret",
    )
    ingested = []
    for event, _delivery in broker.log("lengeas.development.quest.v1") + broker.log(
        "lengeas.development.economy.v1"
    ):
        ingested.append(
            ingestor.ingest_business_envelope(event.envelope(), environment="development")
        )
    assert len(ingested) == 4
    assert all(record.trusted for record in ingested)

    store = InMemoryAnalyticsStore()
    manifests = PartitionPublisher(store, environment="development").publish(ingested)
    assert len(manifests) == 2  # quest_event and economy_transaction partitions
    rows = []
    for manifest in manifests:
        rows.extend(read_partition(store, manifest.object_key))
    assert len(rows) == 4
    statuses = sorted(row["payload_status"] for row in rows if "payload_status" in row)
    assert statuses == ["committed", "completed", "objective_completed", "started"]
    assert all(row["trusted"] for row in rows)
    assert all(len(row["player_pseudonym"]) == 64 for row in rows)
    # No identifier or secret ever reached the lake.
    assert all("player-1" not in str(row) for row in rows)
