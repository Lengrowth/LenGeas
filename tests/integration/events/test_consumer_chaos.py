"""Integration: duplicate, reordered, and poison deliveries against consumers."""

from __future__ import annotations

from datetime import UTC, datetime

from packages.domain.event_consumers import (
    ConsumedRecord,
    ConsumerPolicy,
    EventConsumer,
    InMemoryDeadLetterSink,
    InMemoryProjectionStore,
    QuestProjectionConsumer,
    records_from_events,
)
from packages.domain.event_delivery import InMemoryConsumerInbox
from packages.domain.outbox import InMemoryOutboxStore, commit_actions

NOW = datetime(2026, 12, 21, 13, 30, 0, tzinfo=UTC)
DIGEST = "a" * 64


def quest_stream(player_id: str, stages: tuple[str, ...]) -> list[ConsumedRecord]:
    store = InMemoryOutboxStore()
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id=player_id,
        definition_digest=DIGEST,
        correlation_id=f"corr-{player_id}",
        events=[
            (
                stage,
                {
                    "quest_id": "quest_intro",
                    "definition_digest": DIGEST,
                    **(
                        {"objective_id": "obj_1"} if stage == "quest.objective_completed.v1" else {}
                    ),
                },
            )
            for stage in stages
        ],
        occurred_at=NOW,
        store=store,
    )
    records = records_from_events(created)
    for record in records:
        record.envelope["subject_id"] = "quest_intro"
    return records


def projector_consumer(store: InMemoryProjectionStore) -> EventConsumer:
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
                "quest.expired.v1",
            )
        },
        dead_letters=InMemoryDeadLetterSink(),
    )


def test_failure_duplicate_redelivery_produces_no_duplicate_side_effects() -> None:
    store = InMemoryProjectionStore()
    worker = projector_consumer(store)
    records = quest_stream(
        "player-1", ("quest.started.v1", "quest.objective_completed.v1", "quest.completed.v1")
    )
    first = worker.process(records)
    assert first.processed == 3
    version_after_first = store.version("quest-projector", "game_1:player-1:quest_intro")
    # The broker redelivers the whole batch after a consumer crash.
    second = worker.process(records + records)
    assert second.processed == 0
    assert second.duplicates == 6
    assert store.version("quest-projector", "game_1:player-1:quest_intro") == version_after_first
    assert store.read("quest-projector", "game_1:player-1:quest_intro") == {
        "quest_id": "quest_intro",
        "status": "completed",
        "definition_digest": DIGEST,
        "progress": {},
        "completed_objectives": ["obj_1"],
        "started_at": NOW.isoformat().replace("+00:00", "Z"),
    }


def test_failure_cross_key_reordering_keeps_per_key_projections_correct() -> None:
    """Per-key order is broker-guaranteed; only cross-key arrival order varies."""
    store = InMemoryProjectionStore()
    worker = projector_consumer(store)
    first = quest_stream("player-1", ("quest.started.v1", "quest.completed.v1"))
    second = quest_stream("player-2", ("quest.started.v1", "quest.claimed.v1"))
    # Interleave the two keys arbitrarily but keep each key's own order.
    interleaved = [second[0], first[0], second[1], first[1]]
    outcome = worker.process(interleaved)
    assert outcome.processed == 4
    assert outcome.dead_lettered == 0
    assert store.read("quest-projector", "game_1:player-1:quest_intro") is not None
    assert store.read("quest-projector", "game_1:player-1:quest_intro")["status"] == "completed"
    assert store.read("quest-projector", "game_1:player-2:quest_intro")["status"] == "claimed"


def test_failure_poison_event_dead_letters_and_the_stream_continues() -> None:
    store = InMemoryProjectionStore()
    sink = InMemoryDeadLetterSink()

    def poison(envelope: dict[str, object]) -> None:
        if envelope.get("event_id") == "poison-target":
            raise RuntimeError("projection write refused")
        QuestProjectionConsumer(store).apply_event(envelope)  # type: ignore[arg-type]

    worker = EventConsumer(
        name="quest-projector",
        inbox=InMemoryConsumerInbox(),
        handlers={
            event_type: poison
            for event_type in (
                "quest.started.v1",
                "quest.objective_completed.v1",
                "quest.completed.v1",
            )
        },
        dead_letters=sink,
        policy=ConsumerPolicy(max_retries=1),
    )
    healthy = quest_stream("player-1", ("quest.started.v1",))
    poisoned = quest_stream("player-2", ("quest.started.v1",))
    poisoned[0].envelope["event_id"] = "poison-target"
    outcome = worker.process(healthy + poisoned + healthy)
    assert outcome.processed == 1
    assert outcome.duplicates == 1
    assert outcome.dead_lettered == 1
    entries = sink.entries()
    assert len(entries) == 1
    assert entries[0].event_id == "poison-target"
    assert entries[0].reason.startswith("handler_failed:RuntimeError")
    assert entries[0].topic == "lengeas.development.quest.dlq.v1"
    assert store.read("quest-projector", "game_1:player-1:quest_intro") is not None


def test_failure_projection_rebuild_from_the_full_stream_is_byte_identical() -> None:
    live_store = InMemoryProjectionStore()
    worker = projector_consumer(live_store)
    records = quest_stream(
        "player-1",
        ("quest.started.v1", "quest.objective_completed.v1", "quest.completed.v1"),
    )
    worker.process(records)

    rebuilt_store = InMemoryProjectionStore()
    rebuilder = projector_consumer(rebuilt_store)
    rebuilder.process(records)  # full-stream replay, inbox fresh
    live = live_store.read("quest-projector", "game_1:player-1:quest_intro")
    rebuilt = rebuilt_store.read("quest-projector", "game_1:player-1:quest_intro")
    assert live is not None
    assert rebuilt == live
