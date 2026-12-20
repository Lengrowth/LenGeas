"""Phase 10 event consumer unit tests: dedupe, retries, poison, projections."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from packages.domain.event_consumers import (
    AchievementProjectionConsumer,
    ConsumedRecord,
    ConsumerError,
    ConsumerPolicy,
    EventConsumer,
    InMemoryDeadLetterSink,
    InMemoryProjectionStore,
    QuestProjectionConsumer,
    causation_for,
    records_from_events,
)
from packages.domain.event_delivery import InMemoryConsumerInbox
from packages.domain.ids import new_uuid7
from packages.domain.outbox import InMemoryOutboxStore, commit_actions

NOW = datetime(2026, 12, 21, 13, 0, 0, tzinfo=UTC)
DIGEST = "a" * 64


def quest_records(*, player_id: str = "player-1", count: int = 3) -> list[ConsumedRecord]:
    store = InMemoryOutboxStore()
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id=player_id,
        definition_digest=DIGEST,
        correlation_id="corr-1",
        events=[
            ("quest.started.v1", {"quest_id": f"quest-{index}", "definition_digest": DIGEST})
            for index in range(count)
        ],
        occurred_at=NOW,
        store=store,
    )
    return records_from_events(created)


def consumer(
    handlers: dict[str, Any] | None = None, *, policy: ConsumerPolicy | None = None
) -> tuple[EventConsumer, InMemoryDeadLetterSink, InMemoryConsumerInbox]:
    applied: list[dict[str, Any]] = []

    def handler(envelope: dict[str, Any]) -> None:
        applied.append(dict(envelope))

    sink = InMemoryDeadLetterSink()
    inbox = InMemoryConsumerInbox()
    worker = EventConsumer(
        name="quest-projector",
        inbox=inbox,
        handlers=handlers or {"quest.started.v1": handler},
        dead_letters=sink,
        policy=policy,
    )
    return worker, sink, inbox


def test_positive_consumer_applies_each_event_once_and_commits_offsets() -> None:
    worker, sink, _ = consumer()
    records = quest_records(count=4)
    outcome = worker.process(records)
    assert outcome.processed == 4
    assert outcome.duplicates == 0
    assert outcome.dead_lettered == 0
    assert outcome.committed == 4
    assert sink.entries() == ()


def test_positive_duplicate_delivery_never_applies_a_side_effect_twice() -> None:
    worker, _, inbox = consumer()
    records = quest_records(count=3)
    assert worker.process(records).processed == 3
    replayed = worker.process(records + records)
    assert replayed.processed == 0
    assert replayed.duplicates == 6
    assert replayed.committed == 6
    assert len(inbox._records) == 3  # noqa: SLF001 - dedupe key count


def test_positive_reordering_across_partition_keys_is_tolerated() -> None:
    """Keys interleave freely; per-key order stays broker-guaranteed."""
    worker, _, _ = consumer()
    first = quest_records(player_id="player-1", count=2)
    second = quest_records(player_id="player-2", count=2)
    outcome = worker.process([second[0], first[0], second[1], first[1]])
    assert outcome.processed == 4
    assert outcome.dead_lettered == 0


def test_positive_quest_projection_consumer_builds_replay_safe_projections() -> None:
    store = InMemoryProjectionStore()
    projector = QuestProjectionConsumer(store)
    worker = EventConsumer(
        name="quest-projector",
        inbox=InMemoryConsumerInbox(),
        handlers={
            "quest.started.v1": projector.handler(),
            "quest.objective_completed.v1": projector.handler(),
            "quest.completed.v1": projector.handler(),
        },
        dead_letters=InMemoryDeadLetterSink(),
    )
    store_buffer = InMemoryOutboxStore()
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id="corr-1",
        events=[
            ("quest.started.v1", {"quest_id": "quest_intro", "definition_digest": DIGEST}),
            (
                "quest.objective_completed.v1",
                {"quest_id": "quest_intro", "objective_id": "obj_1", "definition_digest": DIGEST},
            ),
            ("quest.completed.v1", {"quest_id": "quest_intro", "definition_digest": DIGEST}),
        ],
        occurred_at=NOW,
        store=store_buffer,
    )
    records = records_from_events(created)
    for record in records:
        record.envelope["subject_id"] = record.envelope["payload"]["quest_id"]
    assert worker.process(records).processed == 3
    projection = projector.projection("game_1", "player-1", "quest_intro")
    assert projection is not None
    assert projection["status"] == "completed"
    assert projection["completed_objectives"] == ["obj_1"]
    assert projection["definition_digest"] == DIGEST

    # Replay the whole stream: projections converge to the same bytes.
    fresh_store = InMemoryProjectionStore()
    fresh = QuestProjectionConsumer(fresh_store)
    for record in records:
        fresh.apply_event(record.envelope)
    assert fresh_store.read("quest-projector", "game_1:player-1:quest_intro") == projection


def test_positive_achievement_projection_consumer_tracks_unlocks() -> None:
    store = InMemoryProjectionStore()
    projector = AchievementProjectionConsumer(store)
    buffer = InMemoryOutboxStore()
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id="corr-2",
        events=[
            ("achievement.progressed.v1", {"achievement_id": "ach_1", "progress": 4}),
            ("achievement.unlocked.v1", {"achievement_id": "ach_1", "times_unlocked": 1}),
        ],
        occurred_at=NOW,
        store=buffer,
    )
    for record in records_from_events(created):
        record.envelope["subject_id"] = record.envelope["payload"]["achievement_id"]
        projector.apply_event(record.envelope)
    projection = projector.projection("game_1", "player-1", "ach_1")
    assert projection is not None
    assert projection["progress"] == 4
    assert projection["unlocked"] is True
    assert projection["times_unlocked"] == 1


def test_positive_causation_context_inherits_from_the_consumed_event() -> None:
    records = quest_records(count=1)
    context = causation_for(records[0].envelope)
    assert context["causation_id"] == records[0].envelope["event_id"]
    assert context["correlation_id"] == records[0].envelope["correlation_id"]


def test_negative_consumer_requires_name_and_handlers() -> None:
    sink = InMemoryDeadLetterSink()
    inbox = InMemoryConsumerInbox()

    def handler(envelope: dict[str, Any]) -> None:
        del envelope

    with pytest.raises(ConsumerError, match="consumer_name_required"):
        EventConsumer(
            name="",
            inbox=inbox,
            handlers={"quest.started.v1": handler},
            dead_letters=sink,
        )
    with pytest.raises(ConsumerError, match="consumer_handlers_required"):
        EventConsumer(
            name="quest-projector",
            inbox=inbox,
            handlers={},
            dead_letters=sink,
        )


def test_failure_unregistered_and_schema_invalid_events_dead_letter_with_reason() -> None:
    worker, sink, _ = consumer()
    record = quest_records(count=1)[0]
    record.envelope["type"] = "quest.unknown.v1"
    outcome = worker.process([record])
    assert outcome.dead_lettered == 1
    assert sink.entries()[0].reason.startswith("catalog_violation:")
    assert sink.entries()[0].topic.endswith(".dlq.v1")

    broken = quest_records(count=1)[0]
    broken.envelope["payload"]["quest_id"] = 42
    outcome = worker.process([broken])
    assert outcome.dead_lettered == 1
    assert "payload_field_type_mismatch" in sink.entries()[1].reason


def test_failure_poison_handlers_retry_then_dead_letter_without_side_effects() -> None:
    calls: list[str] = []

    def poison(envelope: dict[str, Any]) -> None:
        del envelope
        calls.append("boom")
        raise RuntimeError("projection store offline")

    sink = InMemoryDeadLetterSink()
    worker = EventConsumer(
        name="quest-projector",
        inbox=InMemoryConsumerInbox(),
        handlers={"quest.started.v1": poison},
        dead_letters=sink,
        policy=ConsumerPolicy(max_retries=2),
    )
    records = quest_records(count=1)
    outcome = worker.process(records)
    assert outcome.dead_lettered == 1
    assert len(calls) == 3  # one attempt plus two retries
    assert outcome.retries == 2
    entry = sink.entries()[0]
    assert entry.reason.startswith("handler_failed:RuntimeError")
    assert entry.event_id == records[0].envelope["event_id"]

    # The poison record is inbox-recorded: redelivery cannot loop forever.
    replay = worker.process(records)
    assert replay.duplicates == 1
    assert replay.processed == 0
    assert len(sink.entries()) == 1


def test_failure_flaky_handler_recovers_within_the_retry_budget() -> None:
    attempts: list[int] = []

    def flaky(envelope: dict[str, Any]) -> None:
        del envelope
        attempts.append(len(attempts))
        if len(attempts) < 2:
            raise RuntimeError("transient")

    worker = EventConsumer(
        name="quest-projector",
        inbox=InMemoryConsumerInbox(),
        handlers={"quest.started.v1": flaky},
        dead_letters=InMemoryDeadLetterSink(),
        policy=ConsumerPolicy(max_retries=3),
    )
    outcome = worker.process(quest_records(count=1))
    assert outcome.processed == 1
    assert outcome.retries == 1
    assert outcome.dead_lettered == 0


def test_security_consumer_isolation_is_scoped_by_consumer_identity() -> None:
    worker_a, _, inbox_a = consumer()
    worker_b, _, _ = consumer()
    records = quest_records(count=2)
    assert worker_a.process(records).processed == 2
    # A second consumer group processes the same stream independently.
    assert worker_b.process(records).processed == 2
    assert len(inbox_a._records) == 2  # noqa: SLF001


def test_determinism_projection_rebuilds_are_byte_stable() -> None:
    store = InMemoryProjectionStore()
    projector = QuestProjectionConsumer(store)
    events: list[dict[str, Any]] = []
    for index, event_type in enumerate(
        ("quest.started.v1", "quest.objective_completed.v1", "quest.completed.v1")
    ):
        envelope: dict[str, Any] = {
            "event_id": new_uuid7(),
            "type": event_type,
            "occurred_at": NOW.isoformat().replace("+00:00", "Z"),
            "game_id": "game_1",
            "player_id": "player-1",
            "subject_id": "quest_intro",
            "definition_digest": DIGEST,
            "correlation_id": "corr-1",
            "payload": {"quest_id": "quest_intro", "definition_digest": DIGEST},
        }
        if event_type == "quest.objective_completed.v1":
            envelope["payload"]["objective_id"] = f"obj_{index}"
        events.append(envelope)
    for envelope in events:
        projector.apply_event(envelope)
    first = projector.projection("game_1", "player-1", "quest_intro")

    rebuilt = QuestProjectionConsumer(InMemoryProjectionStore())
    for envelope in events:
        rebuilt.apply_event(envelope)
    assert rebuilt.projection("game_1", "player-1", "quest_intro") == first
