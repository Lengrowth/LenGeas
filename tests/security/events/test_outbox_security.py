"""Security: outbox scope, partition, and replay-abuse controls."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import jsonschema
import pytest

from packages.domain.ids import new_uuid7
from packages.domain.outbox import (
    InMemoryEventBroker,
    InMemoryOutboxStore,
    OutboxError,
    OutboxEvent,
    OutboxPolicy,
    OutboxPublisher,
    commit_actions,
)

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
DIGEST = "e" * 64
ENVELOPE_SCHEMA = json.loads(
    __import__("pathlib")
    .Path("packages/schemas/events/event-envelope.schema.json")
    .read_text(encoding="utf-8")
)


def record(
    *,
    studio_id: str = "studio-1",
    game_id: str = "game_1",
    player_id: str | None = "player-1",
) -> OutboxEvent:
    return OutboxEvent(
        new_uuid7(),
        "economy.action_committed.v1",
        NOW,
        "runtime",
        studio_id,
        game_id,
        player_id,
        DIGEST,
        "corr-1",
        {"transaction_id": "t-1"},
    )


def test_security_events_always_carry_tenant_scope() -> None:
    """No event may exist without studio and game identity."""
    for kwargs in ({"studio_id": ""}, {"game_id": ""}):
        with pytest.raises(OutboxError):
            record(**kwargs)  # type: ignore[arg-type]


def test_security_partition_keys_never_leak_beyond_declared_identifiers() -> None:
    scoped = record(player_id="player-1")
    assert scoped.partition_key() == "game_1:player-1"
    match = OutboxEvent(
        new_uuid7(),
        "match.state_changed.v1",
        NOW,
        "match-service",
        "studio-1",
        "game_1",
        None,
        DIGEST,
        "corr-1",
        {"match_id": "match-1", "status": "started"},
        match_id="match-1",
    )
    assert match.partition_key() == "match-1"


def test_security_replay_cannot_duplicate_delivered_events() -> None:
    store = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    holder = {"now": NOW}
    publisher = OutboxPublisher(store, broker, clock=lambda: holder["now"])
    original = record()
    assert store.append(original, created_at=NOW) is True
    # The same event id can never enqueue twice: append is idempotent, and a
    # delivered record is terminal so the conflict path can never resurrect it.
    assert store.append(original, created_at=NOW) is False
    assert publisher.publish_pending().published == 1
    assert store.append(original, created_at=NOW) is False
    assert publisher.publish_pending().pending == 0
    assert len(broker.log("lengeas.development.economy.v1")) == 1
    # commit_actions always mints fresh event ids, so a replayed commit stream
    # is a new logical event, never a duplicate delivery of the old one.
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id="corr-1",
        events=[("quest.started.v1", {"quest_id": "q1", "definition_digest": DIGEST})],
        occurred_at=NOW,
        store=store,
    )
    assert created[0].event_id != original.event_id


def test_security_stale_lease_tokens_cannot_hijack_records() -> None:
    store = InMemoryOutboxStore()
    store.append(record(), created_at=NOW)
    first = store.lease_pending(now=NOW, limit=1, lease_seconds=60)[0]
    # A second scheduler steals the record only after the lease really expires.
    with pytest.raises(OutboxError, match="lease_limit_invalid"):
        store.lease_pending(now=NOW, limit=0, lease_seconds=60)
    later = NOW + timedelta(seconds=61)
    stolen = store.lease_pending(now=later, limit=1, lease_seconds=60)[0]
    assert stolen.lease_token != first.lease_token
    # The first holder's token no longer authorizes anything.
    with pytest.raises(OutboxError, match="lease_not_held"):
        store.release(first.event.event_id, lease_token=first.lease_token, now=later)


def test_security_envelope_schema_rejects_forged_records() -> None:
    good = record().envelope()
    jsonschema.validate(good, ENVELOPE_SCHEMA)  # type: ignore[no-untyped-call]
    forged = dict(good)
    forged["event_id"] = "00000000-0000-0000-0000-000000000000"
    with pytest.raises(jsonschema.ValidationError):  # type: ignore[no-untyped-call]
        jsonschema.validate(forged, ENVELOPE_SCHEMA)  # type: ignore[no-untyped-call]
    unscoped = dict(good)
    unscoped["game_id"] = "Not A Valid Game"
    with pytest.raises(jsonschema.ValidationError):  # type: ignore[no-untyped-call]
        jsonschema.validate(unscoped, ENVELOPE_SCHEMA)  # type: ignore[no-untyped-call]


def test_security_publisher_never_crosses_environment_topics() -> None:
    store = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    holder = {"now": NOW}
    publisher = OutboxPublisher(
        store,
        broker,
        clock=lambda: holder["now"],
        policy=OutboxPolicy(environment="production"),
    )
    store.append(record(), created_at=NOW)
    publisher.publish_pending()
    ((event, delivery),) = broker.log("lengeas.production.economy.v1")
    assert delivery.topic == "lengeas.production.economy.v1"
    assert event.studio_id == "studio-1"
    assert broker.log("lengeas.development.economy.v1") == []
