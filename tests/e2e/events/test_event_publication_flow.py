"""E2E: committed actions publish through the outbox to the broker."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import jsonschema

from packages.domain.event_catalog import load_catalog
from packages.domain.outbox import (
    InMemoryEventBroker,
    InMemoryOutboxStore,
    OutboxPublisher,
    commit_actions,
)

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
DIGEST = "d" * 64
CATALOG = load_catalog()
ENVELOPE_SCHEMA = json.loads(
    __import__("pathlib")
    .Path("packages/schemas/events/event-envelope.schema.json")
    .read_text(encoding="utf-8")
)


def test_e2e_action_commit_to_broker_flow() -> None:
    store = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    holder = {"now": NOW}
    publisher = OutboxPublisher(store, broker, clock=lambda: holder["now"])

    correlation = "corr-e2e"
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id=correlation,
        events=[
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
            (
                "quest.objective_completed.v1",
                {
                    "quest_id": "quest_intro",
                    "objective_id": "obj_1",
                    "definition_digest": DIGEST,
                },
            ),
            (
                "progression.node_completed.v1",
                {"node_id": "node_1"},
            ),
        ],
        occurred_at=NOW,
        store=store,
    )
    outcome = publisher.publish_pending()
    assert outcome.published == 3
    assert outcome.fully_drained

    for record in created:
        entry = CATALOG.event(record.event_type)
        delivery = store.delivery(record.event_id)
        assert delivery is not None
        assert delivery.topic == CATALOG.topic("development", entry.domain)
        jsonschema.validate(record.envelope(), ENVELOPE_SCHEMA)  # type: ignore[no-untyped-call]
        assert record.correlation_id == correlation

    economy_log = broker.log("lengeas.development.economy.v1")
    quest_log = broker.log("lengeas.development.quest.v1")
    progression_log = broker.log("lengeas.development.progression.v1")
    assert len(economy_log) == 1
    assert len(quest_log) == 1
    assert len(progression_log) == 1

    # The daily stall job finds nothing to page about after a healthy drain.
    from packages.domain.outbox import OutboxStallDetector

    detector = OutboxStallDetector(store, clock=lambda: NOW + timedelta(seconds=10))
    assert detector.report()["stalled"] == 0
