"""E2E: outbox to broker to consumer projections, then replay rebuild."""

from __future__ import annotations

from datetime import UTC, datetime

from packages.domain.event_consumers import (
    ConsumedRecord,
    EventConsumer,
    InMemoryDeadLetterSink,
    InMemoryProjectionStore,
    QuestProjectionConsumer,
)
from packages.domain.event_delivery import InMemoryConsumerInbox
from packages.domain.outbox import (
    InMemoryEventBroker,
    InMemoryOutboxStore,
    OutboxPublisher,
    commit_actions,
)

NOW = datetime(2026, 12, 21, 14, 0, 0, tzinfo=UTC)
DIGEST = "a" * 64


def build_consumer(store: InMemoryProjectionStore) -> EventConsumer:
    projector = QuestProjectionConsumer(store)
    return EventConsumer(
        name="quest-projector",
        inbox=InMemoryConsumerInbox(),
        handlers={
            event_type: projector.handler()
            for event_type in (
                "quest.started.v1",
                "quest.objective_completed.v1",
                "quest.completed.v1",
                "quest.claimed.v1",
            )
        },
        dead_letters=InMemoryDeadLetterSink(),
    )


def test_e2e_publish_consume_and_replay_rebuild() -> None:
    store = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    holder = {"now": NOW}
    publisher = OutboxPublisher(store, broker, clock=lambda: holder["now"])

    commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id="corr-e2e",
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
            ("quest.claimed.v1", {"quest_id": "quest_intro", "definition_digest": DIGEST}),
        ],
        occurred_at=NOW,
        store=store,
    )
    outcome = publisher.publish_pending()
    assert outcome.published == 4
    topic = "lengeas.development.quest.v1"
    log = broker.log(topic)
    assert len(log) == 4

    envelopes: list[dict[str, object]] = []
    for event, delivery in log:
        envelope = dict(event.envelope())
        envelope["subject_id"] = envelope["payload"]["quest_id"]
        envelopes.append(envelope)
        assert delivery.key == "game_1:player-1"
    records = [
        ConsumedRecord(topic, 0, index, envelope, "game_1:player-1")
        for index, envelope in enumerate(envelopes)
    ]

    live_store = InMemoryProjectionStore()
    consumer = build_consumer(live_store)
    processed = consumer.process(records)
    assert processed.processed == 4
    assert processed.duplicates == 0
    live = live_store.read("quest-projector", "game_1:player-1:quest_intro")
    assert live is not None
    assert live["status"] == "claimed"
    assert live["completed_objectives"] == ["obj_1"]

    # Redelivery after a consumer crash applies nothing new.
    redelivered = consumer.process(records)
    assert redelivered.duplicates == 4
    assert live_store.version("quest-projector", "game_1:player-1:quest_intro") == 4

    # Full-stream replay into a rebuilt projector converges to identical bytes.
    rebuilt_store = InMemoryProjectionStore()
    rebuilder = QuestProjectionConsumer(rebuilt_store)
    for envelope in envelopes:
        rebuilder.apply_event(envelope)
    assert rebuilt_store.read("quest-projector", "game_1:player-1:quest_intro") == live
