"""Phase 10 outbox publisher and event catalog unit tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.event_catalog import (
    EventCatalogError,
    load_catalog,
    validate_payload,
)
from packages.domain.ids import new_uuid7
from packages.domain.outbox import (
    BrokerDelivery,
    BrokerRejected,
    InMemoryEventBroker,
    InMemoryOutboxStore,
    OutboxError,
    OutboxEvent,
    OutboxPolicy,
    OutboxPublisher,
    OutboxStallDetector,
    commit_actions,
    dead_letter_topic_name,
    topic_name,
)

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
DIGEST = "a" * 64
CATALOG = load_catalog()


def event(
    event_type: str = "economy.action_committed.v1",
    *,
    event_id: str | None = None,
    player_id: str | None = "player-1",
    match_id: str | None = None,
    payload: dict[str, object] | None = None,
    studio_id: str = "studio-1",
    game_id: str = "game_1",
    traceparent: str | None = None,
) -> OutboxEvent:
    default_payload: dict[str, object] = {
        "transaction_id": "t-1",
        "receipt_id": "r-1",
        "studio_id": studio_id,
        "game_id": game_id,
        "player_id": player_id or "",
        "status": "pending",
    }
    return OutboxEvent(
        event_id or new_uuid7(),
        event_type,
        NOW,
        "runtime",
        studio_id,
        game_id,
        player_id,
        DIGEST,
        new_uuid7(),
        payload if payload is not None else default_payload,
        match_id=match_id,
        traceparent=traceparent,
    )


def clock(start: datetime = NOW) -> list[datetime]:
    current = {"value": start}
    return [current]  # type: ignore[list-item]


def make_publisher(
    *, available: bool = True, policy: OutboxPolicy | None = None
) -> tuple[InMemoryOutboxStore, InMemoryEventBroker, OutboxPublisher, datetime]:
    store = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    broker.set_available(available)
    holder = {"now": NOW}

    def tick() -> datetime:
        return holder["now"]

    publisher = OutboxPublisher(store, broker, clock=tick, policy=policy)
    return store, broker, publisher, holder["now"]


def test_positive_publisher_leases_publishes_and_marks_delivered_with_metadata() -> None:
    store, broker, publisher, _ = make_publisher()
    record = event()
    assert store.append(record, created_at=NOW)
    outcome = publisher.publish_pending()
    assert outcome.published == 1
    assert outcome.pending == 0
    delivery = store.delivery(record.event_id)
    assert delivery is not None
    assert delivery.topic == "lengeas.development.economy.v1"
    assert delivery.key == "game_1:player-1"
    assert delivery.sequence == 1
    assert store.record(record.event_id).status == "delivered"  # type: ignore[union-attr]
    stored_ids = [
        stored.event_id for stored in broker.records(delivery.topic, key="game_1:player-1")
    ]
    assert stored_ids == [record.event_id]


def test_positive_match_events_partition_by_match_id() -> None:
    store, broker, publisher, _ = make_publisher()
    match_event = event("match.state_changed.v1", player_id=None, match_id="match-9")
    store.append(match_event, created_at=NOW)
    publisher.publish_pending()
    delivery = store.delivery(match_event.event_id)
    assert delivery is not None
    assert delivery.key == "match-9"


def test_positive_topic_names_follow_the_catalog_contract() -> None:
    assert topic_name("staging", "economy") == "lengeas.staging.economy.v1"
    assert dead_letter_topic_name("staging", "economy") == "lengeas.staging.economy.dlq.v1"
    assert CATALOG.topic("production", "timer") == "lengeas.production.timer.v1"
    assert CATALOG.dead_letter_topic("production", "timer") == "lengeas.production.timer.dlq.v1"


def test_positive_wire_envelope_matches_the_documented_shape() -> None:
    import json

    import jsonschema

    schema = json.loads(
        (
            __import__("pathlib").Path("packages/schemas/events/event-envelope.schema.json")
        ).read_text(encoding="utf-8")
    )
    record = event(traceparent="00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01")
    envelope = record.envelope()
    jsonschema.validate(envelope, schema)  # type: ignore[no-untyped-call]
    assert envelope["type"] == "economy.action_committed.v1"
    assert envelope["definition_digest"] == DIGEST
    assert envelope["traceparent"].startswith("00-")
    assert record.canonical_bytes() == record.canonical_bytes()
    del json


def test_negative_invalid_event_records_are_rejected() -> None:
    with pytest.raises(OutboxError, match="event_id_invalid"):
        event(event_id="not-a-uuid")
    with pytest.raises(OutboxError, match="event_type_invalid"):
        event("no-version")
    with pytest.raises(OutboxError, match="event_scope_required"):
        event(studio_id="")
    with pytest.raises(OutboxError, match="partition_key_unavailable"):
        event(player_id=None)


def test_negative_lease_holders_are_enforced() -> None:
    store = InMemoryOutboxStore()
    record = event()
    store.append(record, created_at=NOW)
    leases = store.lease_pending(now=NOW, limit=5, lease_seconds=60)
    assert len(leases) == 1
    delivery = BrokerDelivery("lengeas.development.economy.v1", 0, 0, 1, "p", "game_1:player-1")
    with pytest.raises(OutboxError, match="event_not_found"):
        store.complete("unknown", lease_token=leases[0].lease_token, delivery=delivery, now=NOW)
    with pytest.raises(OutboxError, match="lease_not_held"):
        store.complete(record.event_id, lease_token="wrong-token", delivery=delivery, now=NOW)
    expired = NOW + timedelta(seconds=61)
    with pytest.raises(OutboxError, match="lease_expired"):
        store.complete(
            record.event_id, lease_token=leases[0].lease_token, delivery=delivery, now=expired
        )


def test_negative_expired_leases_are_re_leasable() -> None:
    store = InMemoryOutboxStore()
    record = event()
    store.append(record, created_at=NOW)
    first = store.lease_pending(now=NOW, limit=5, lease_seconds=60)
    assert len(first) == 1
    second = store.lease_pending(now=NOW + timedelta(seconds=61), limit=5, lease_seconds=60)
    assert len(second) == 1
    assert second[0].lease_token != first[0].lease_token


def test_failure_broker_outage_releases_without_consuming_attempts() -> None:
    store, broker, publisher, _ = make_publisher(available=False)
    record = event()
    store.append(record, created_at=NOW)
    outcome = publisher.publish_pending()
    assert outcome.released == 1
    assert outcome.published == 0
    assert outcome.pending == 1
    assert store.record(record.event_id).attempts == 0  # type: ignore[union-attr]
    broker.set_available(True)
    drained = publisher.publish_pending()
    assert drained.published == 1
    assert drained.pending == 0


def test_failure_rejections_consume_attempts_and_dead_letter_at_max() -> None:
    store = InMemoryOutboxStore()

    class RejectingBroker(InMemoryEventBroker):
        def publish(  # type: ignore[override]
            self, topic: str, key: str, evt: OutboxEvent, producer_id: str
        ) -> BrokerDelivery:
            raise BrokerRejected("record_too_large")

    broker = RejectingBroker()
    holder = {"now": NOW}
    publisher = OutboxPublisher(
        store,
        broker,
        clock=lambda: holder["now"],
        policy=OutboxPolicy(max_attempts=3, retry_backoff_seconds=0),
    )
    record = event()
    store.append(record, created_at=NOW)
    for attempt in range(2):
        outcome = publisher.publish_pending()
        assert outcome.failed == 1
        assert outcome.dead_lettered == 0
        holder["now"] = holder["now"] + timedelta(seconds=1)
        stored = store.record(record.event_id)
        assert stored is not None
        assert stored.attempts == attempt + 1
        assert stored.status == "retrying"
    terminal = publisher.publish_pending()
    assert terminal.dead_lettered == 1
    assert terminal.failed == 0
    stored = store.record(record.event_id)
    assert stored is not None
    assert stored.status == "dead_letter"
    dead = broker.dead_letters()
    assert len(dead) == 1
    assert dead[0][0] == "lengeas.development.economy.dlq.v1"


def test_failure_crash_between_publish_and_mark_deduplicates_on_replay() -> None:
    store, broker, _, _ = make_publisher()
    record = event()
    store.append(record, created_at=NOW)
    leases = store.lease_pending(now=NOW, limit=5, lease_seconds=600)
    assert len(leases) == 1
    # Simulated crash: broker accepted the record, store never marked delivered.
    broker.publish(record.topic("development"), record.partition_key(), record, "outbox-publisher")
    # Lease expires; a fresh publisher replays the backlog.
    holder = {"now": NOW + timedelta(seconds=601)}
    publisher = OutboxPublisher(store, broker, clock=lambda: holder["now"])
    outcome = publisher.replay_backlog()
    assert outcome.duplicates == 1
    assert outcome.published == 0
    assert outcome.fully_drained
    log = broker.records("lengeas.development.economy.v1", key="game_1:player-1")
    assert [stored.event_id for stored in log] == [record.event_id]


def test_failure_stall_detection_reports_stalled_records() -> None:
    store = InMemoryOutboxStore()
    record = event()
    store.append(record, created_at=NOW)
    holder = {"now": NOW + timedelta(seconds=400)}
    detector = OutboxStallDetector(store, clock=lambda: holder["now"], stall_seconds=300)
    report = detector.report()
    assert report["stalled"] == 1
    assert report["stalled_event_ids"] == [record.event_id]
    fresh = OutboxStallDetector(store, clock=lambda: NOW, stall_seconds=300)
    assert fresh.report()["stalled"] == 0


def test_security_events_require_full_scope_and_never_carry_secrets() -> None:
    record = event()
    envelope = record.envelope()
    assert envelope["studio_id"] == "studio-1"
    assert envelope["game_id"] == "game_1"
    assert "password" not in str(envelope).lower()
    assert "token" not in str(envelope).lower()
    assert record.partition_key() == "game_1:player-1"


def test_security_delivered_and_dead_letter_records_cannot_be_reused() -> None:
    store, broker, publisher, _ = make_publisher()
    record = event()
    store.append(record, created_at=NOW)
    publisher.publish_pending()
    stale = store.lease_pending(now=NOW, limit=5, lease_seconds=60)
    assert stale == []
    with pytest.raises(OutboxError, match="lease_not_held"):
        store.dead_letter(record.event_id, lease_token="forged", reason="manual", now=NOW)
    del broker


def test_determinism_partition_mapping_and_topic_layout_are_stable() -> None:
    broker = InMemoryEventBroker(partitions=8)
    keys = [f"game_1:player-{index}" for index in range(50)]
    mapping = {key: broker.partition_for(key) for key in keys}
    assert mapping == {key: broker.partition_for(key) for key in keys}
    assert set(mapping.values()) <= set(range(8))


def test_commit_actions_chains_causation_inside_one_transaction() -> None:
    store = InMemoryOutboxStore()
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id="corr-1",
        events=[
            ("economy.action_committed.v1", {"transaction_id": "t-1"}),
            (
                "inventory.item_history.v1",
                {"item_id": "item-1", "player_id": "player-1", "delta": 2},
            ),
        ],
        occurred_at=NOW,
        store=store,
    )
    assert created[0].causation_id is None
    assert created[1].causation_id == created[0].event_id


def test_catalog_registers_every_domain_event_literal() -> None:
    import re
    from pathlib import Path

    pattern = re.compile(r"['\"]([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\.v1)['\"]")
    literals: set[str] = set()
    for path in Path("packages").rglob("*.py"):
        if "__pycache__" in str(path):
            continue
        for match in pattern.finditer(path.read_text(encoding="utf-8", errors="replace")):
            literals.add(match.group(1))
    missing = sorted(
        literal
        for literal in literals
        if literal not in CATALOG.events and literal.rsplit(".", 1)[0] not in CATALOG.events
    )
    assert missing == [], f"uncatalogued event types: {missing}"


def test_catalog_digests_are_stable_and_payloads_type_check() -> None:
    again = load_catalog()
    assert again.digest == CATALOG.digest
    assert len(CATALOG.digest) == 64
    entry = CATALOG.event("economy.action_committed.v1")
    assert entry.partition == "player"
    assert entry.retention_days == 730
    assert entry.analytics == "economy_transaction"
    full_payload = {
        "transaction_id": "t",
        "receipt_id": "r",
        "studio_id": "studio-1",
        "game_id": "game_1",
        "player_id": "player-1",
        "status": "x",
    }
    validate_payload(entry, full_payload)
    with pytest.raises(EventCatalogError, match="payload_field_type_mismatch"):
        validate_payload(entry, {**full_payload, "transaction_id": 5})
    with pytest.raises(EventCatalogError, match="payload_field_missing"):
        validate_payload(entry, {k: v for k, v in full_payload.items() if k != "status"})
    with pytest.raises(EventCatalogError, match="event_type_not_registered"):
        CATALOG.event("economy.unknown.v1")
    with pytest.raises(EventCatalogError, match="topic_domain_not_registered"):
        CATALOG.topic("development", "nope")
