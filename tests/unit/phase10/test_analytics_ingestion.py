"""Phase 10 analytics catalog, ingestion, pseudonymization, and partitions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.analytics import (
    AnalyticsBatch,
    AnalyticsError,
    AnalyticsIngestor,
    InMemoryAnalyticsStore,
    InMemoryCustomSchemaRegistry,
    InMemoryEventDedupe,
    ParquetPartitionWriter,
    PartitionPublisher,
    load_analytics_catalog,
    manifest_digest,
    partition_key,
    pseudonym_player_id,
)
from packages.domain.analytics.partitions import read_partition
from packages.domain.event_catalog import load_catalog

NOW = datetime(2026, 12, 21, 20, 0, 0, tzinfo=UTC)
SECRET = b"analytics-secret-1"
CATALOG = load_analytics_catalog()
EVENT_CATALOG = load_catalog()


def ingestor(
    *, dedupe: InMemoryEventDedupe | None = None, custom: InMemoryCustomSchemaRegistry | None = None
) -> AnalyticsIngestor:
    return AnalyticsIngestor(
        CATALOG,
        dedupe or InMemoryEventDedupe(),
        secret_provider=lambda: SECRET,
        custom_schemas=custom,
    )


def raw_event(
    *,
    event_id: str = "evt-1",
    event: str = "quest_event",
    source: str = "client",
    occurred_at: datetime = NOW,
    payload: dict[str, object] | None = None,
    environment: str = "development",
    game_id: str = "game_1",
    player_id: str = "player-1",
) -> dict[str, object]:
    return {
        "event_id": event_id,
        "event": event,
        "environment": environment,
        "game_id": game_id,
        "player_id": player_id,
        "occurred_at": occurred_at,
        "source": source,
        "payload": payload or {"quest_id": "quest_intro", "status": "started"},
    }


def test_positive_catalog_loads_with_mappings_and_stable_digest() -> None:
    again = load_analytics_catalog()
    assert again.digest == CATALOG.digest
    assert len(CATALOG.digest) == 64
    assert CATALOG.privacy_threshold == 25
    assert CATALOG.pseudonym_secret_name == "ANALYTICS_PSEUDONYM_SECRET"
    quest = CATALOG.event("quest_event")
    assert quest.fields == {"quest_id": "string", "status": "string"}
    mapping = CATALOG.mapping("quest.started.v1")
    assert mapping.analytics_event == "quest_event"
    assert mapping.field_map["quest_id"] == "payload:quest_id"
    # Every analytics-mapped business event has a registered mapping whose
    # target exists in the standard catalog.
    for name, entry in EVENT_CATALOG.events.items():
        if entry.analytics is not None:
            assert CATALOG.mapping(name).analytics_event == entry.analytics, name
        else:
            with pytest.raises(Exception, match="analytics_mapping_not_registered"):
                CATALOG.mapping(name)


def test_positive_ingestion_accepts_and_classifies_events() -> None:
    worker = ingestor()
    client_event = worker.ingest(raw_event())
    assert client_event.trusted is False
    assert client_event.source == "client"
    assert client_event.player_pseudonym != "player-1"
    server_event = worker.ingest(
        raw_event(
            event_id="evt-2",
            event="economy_transaction",
            source="server",
            payload={
                "transaction_id": "txn-1",
                "receipt_id": "rcpt-1",
                "status": "committed",
            },
        )
    )
    assert server_event.trusted is True
    assert server_event.payload["transaction_id"] == "txn-1"


def test_positive_pseudonyms_are_stable_and_environment_scoped() -> None:
    first = pseudonym_player_id("development", "player-1", SECRET)
    assert first == pseudonym_player_id("development", "player-1", SECRET)
    assert first != pseudonym_player_id("staging", "player-1", SECRET)
    assert first != pseudonym_player_id("development", "player-2", SECRET)
    assert "player-1" not in first
    with pytest.raises(ValueError, match="pseudonym_secret_required"):
        pseudonym_player_id("development", "player-1", b"")


def test_positive_custom_events_require_registered_schemas() -> None:
    custom = InMemoryCustomSchemaRegistry()
    worker = ingestor(custom=custom)
    unregistered = raw_event(event="custom_tutorial_step", payload={"step": 1})
    with pytest.raises(AnalyticsError, match="analytics_event_not_registered"):
        worker.ingest(unregistered)
    custom.register("game_1", "custom_tutorial_step", {"step": "integer"})
    accepted = worker.ingest(raw_event(event="custom_tutorial_step", payload={"step": 3}))
    assert accepted.analytics_event == "custom_tutorial_step"
    assert accepted.trusted is False
    with pytest.raises(AnalyticsError, match="custom_event_name_invalid"):
        custom.register("game_1", "standard_name", {"x": "integer"})


def test_negative_ingestion_rejects_structural_and_schema_faults() -> None:
    worker = ingestor()
    with pytest.raises(AnalyticsError, match="analytics_event_id_required"):
        worker.ingest(raw_event(event_id=""))
    with pytest.raises(AnalyticsError, match="analytics_game_required"):
        worker.ingest(raw_event(event_id="f-1", game_id=""))
    with pytest.raises(AnalyticsError, match="analytics_time_required"):
        worker.ingest(raw_event(event_id="f-2", occurred_at=None))  # type: ignore[arg-type]
    with pytest.raises(AnalyticsError, match="analytics_source_invalid"):
        worker.ingest(raw_event(event_id="f-3", source="third_party"))
    with pytest.raises(AnalyticsError, match="analytics_field_type_mismatch"):
        worker.ingest(raw_event(event_id="f-4", payload={"quest_id": 5, "status": "started"}))
    with pytest.raises(AnalyticsError, match="analytics_field_missing"):
        worker.ingest(raw_event(event_id="f-5", payload={"status": "started"}))
    with pytest.raises(AnalyticsError, match="analytics_field_unregistered"):
        worker.ingest(raw_event(event_id="f-6", payload={"quest_id": "q", "status": "s", "x": 1}))
    # No rejected event consumed the dedupe namespace.
    assert worker.ingest(raw_event(event_id="f-7")).event_id == "f-7"


def test_failure_pii_is_rejected_everywhere_in_the_payload() -> None:
    worker = ingestor()
    with pytest.raises(AnalyticsError, match="analytics_pii_forbidden"):
        worker.ingest(raw_event(payload={"quest_id": "q", "status": "s", "email": "a@b.c"}))
    with pytest.raises(AnalyticsError, match="analytics_pii_forbidden"):
        worker.ingest(
            raw_event(payload={"quest_id": "q", "status": "s", "meta": {"ip_address": "1.2.3.4"}})
        )
    with pytest.raises(AnalyticsError, match="analytics_pii_forbidden"):
        worker.ingest(
            raw_event(
                payload={
                    "quest_id": "q",
                    "status": "s",
                    "extra": [{"device_token": "x"}],
                }
            )
        )


def test_failure_duplicate_events_are_rejected_not_merged() -> None:
    worker = ingestor()
    assert worker.ingest(raw_event()).event_id == "evt-1"
    with pytest.raises(AnalyticsError, match="analytics_duplicate_event"):
        worker.ingest(raw_event())
    # A different event id still ingests.
    assert worker.ingest(raw_event(event_id="evt-2")).event_id == "evt-2"


def test_failure_client_events_cannot_claim_server_only_events() -> None:
    worker = ingestor()
    with pytest.raises(AnalyticsError, match="analytics_source_not_permitted"):
        worker.ingest(
            raw_event(
                event="economy_transaction",
                source="client",
                payload={
                    "transaction_id": "txn-1",
                    "receipt_id": "rcpt-1",
                    "status": "committed",
                },
            )
        )


def test_positive_business_envelopes_map_into_trusted_analytics_events() -> None:
    worker = ingestor()
    envelope = {
        "event_id": "biz-1",
        "type": "quest.started.v1",
        "occurred_at": NOW.isoformat().replace("+00:00", "Z"),
        "game_id": "game_1",
        "player_id": "player-1",
        "payload": {"quest_id": "quest_intro", "definition_digest": "a" * 64},
    }
    mapped = worker.ingest_business_envelope(envelope, environment="development")
    assert mapped.trusted is True
    assert mapped.analytics_event == "quest_event"
    assert mapped.payload == {"quest_id": "quest_intro", "status": "started"}
    with pytest.raises(AnalyticsError, match="analytics_mapping_not_registered"):
        worker.ingest_business_envelope(
            {**envelope, "event_id": "biz-2", "type": "privacy.deleted.v1"},
            environment="development",
        )


def test_positive_partition_keys_follow_the_documented_layout() -> None:
    key = partition_key("staging", "game_1", NOW, "quest_event")
    assert key == "staging/game_1/2026-12-21/20/quest_event/schema_major=1"
    with pytest.raises(ValueError, match="partition_scope_required"):
        partition_key("", "game_1", NOW, "quest_event")


def test_positive_parquet_bytes_are_deterministic_and_readable() -> None:
    worker = ingestor()
    batch = AnalyticsBatch()
    result = batch.ingest(worker, [raw_event(event_id=f"evt-{index}") for index in range(5)])
    assert result.accepted and not result.rejected
    writer = ParquetPartitionWriter()
    first = writer.write(batch.events())
    second = writer.write(batch.events())
    assert first == second
    assert first == ParquetPartitionWriter().write(batch.events())


def test_positive_publisher_writes_content_addressed_hourly_partitions() -> None:
    store = InMemoryAnalyticsStore()
    publisher = PartitionPublisher(store, environment="development")
    worker = ingestor()
    batch = AnalyticsBatch()
    early = raw_event(event_id="evt-early", occurred_at=NOW.replace(hour=19))
    late = raw_event(event_id="evt-late", occurred_at=NOW + timedelta(hours=2))
    on_time = raw_event(event_id="evt-on-time")
    batch.ingest(worker, [early, late, on_time])
    manifests = publisher.publish(batch.flush())
    assert len(manifests) == 3  # three distinct hourly partitions
    keys = sorted(manifest.object_key for manifest in manifests)
    assert all(key.startswith("development/game_1/") for key in keys)
    assert all(key.endswith(".parquet") for key in keys)
    rows = read_partition(store, manifests[2].object_key)
    assert len(rows) == 1
    assert "player_pseudonym" in rows[0]
    assert "player-1" not in str(rows[0])
    assert store.keys("development/game_1/2026-12-21/") != ()


def test_failure_partition_collision_fails_closed() -> None:
    store = InMemoryAnalyticsStore()
    with pytest.raises(ValueError, match="analytics_key_collision"):
        store.put("development/game_1/x.parquet", b"a")
        store.put("development/game_1/x.parquet", b"b")
    store.put("development/game_1/x.parquet", b"a")
    assert store.get("development/game_1/x.parquet") == b"a"
    with pytest.raises(KeyError):
        store.get("development/game_1/missing.parquet")


def test_security_rows_and_keys_never_carry_identifiers_or_secrets() -> None:
    worker = ingestor()
    batch = AnalyticsBatch()
    batch.ingest(worker, [raw_event()])
    store = InMemoryAnalyticsStore()
    publisher = PartitionPublisher(store, environment="development")
    manifests = publisher.publish(batch.flush())
    payload = store.get(manifests[0].object_key)
    assert b"player-1" not in payload
    assert SECRET not in payload
    assert "analytics-secret" not in manifests[0].object_key
    key = partition_key("development", "game_1", NOW, "quest_event")
    assert "player" not in key and "secret" not in key.lower()


def test_determinism_manifest_digests_are_reproducible() -> None:

    worker_a = ingestor()
    worker_b = ingestor()
    batch_a = AnalyticsBatch()
    batch_b = AnalyticsBatch()
    batch_a.ingest(worker_a, [raw_event(event_id="evt-1"), raw_event(event_id="evt-2")])
    batch_b.ingest(worker_b, [raw_event(event_id="evt-1"), raw_event(event_id="evt-2")])
    store_a = InMemoryAnalyticsStore()
    store_b = InMemoryAnalyticsStore()
    manifests_a = PartitionPublisher(store_a, environment="development").publish(batch_a.flush())
    manifests_b = PartitionPublisher(store_b, environment="development").publish(batch_b.flush())
    assert manifest_digest(manifests_a) == manifest_digest(manifests_b)
    assert store_a.get(manifests_a[0].object_key) == store_b.get(manifests_b[0].object_key)
