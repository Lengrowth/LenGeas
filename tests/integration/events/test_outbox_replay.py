"""Integration: broker outage, backlog replay, and exactly-once publication."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from packages.domain.ids import new_uuid7
from packages.domain.outbox import (
    InMemoryEventBroker,
    InMemoryOutboxStore,
    OutboxPolicy,
    OutboxPublisher,
    OutboxStallDetector,
    commit_actions,
)

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
DIGEST = "c" * 64


def test_failure_msk_outage_buffers_commits_and_replays_exactly_once() -> None:
    """Stop MSK while committing actions; drain the outbox after restart."""
    store = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    holder = {"now": NOW}
    publisher = OutboxPublisher(
        store,
        broker,
        clock=lambda: holder["now"],
        policy=OutboxPolicy(lease_seconds=1, stall_seconds=5),
    )

    broker.set_available(False)
    committed = 0
    for batch in range(5):
        events = commit_actions(
            studio_id="studio-1",
            game_id="game_1",
            player_id=f"player-{batch}",
            definition_digest=DIGEST,
            correlation_id=new_uuid7(),
            events=[
                ("economy.action_committed.v1", {"transaction_id": f"t-{batch}-{index}"})
                for index in range(4)
            ],
            occurred_at=holder["now"],
            store=store,
        )
        committed += len(events)
        holder["now"] = holder["now"] + timedelta(seconds=1)
        outcome = publisher.publish_pending()
        assert outcome.released == min((batch + 1) * 4, publisher.policy.batch_limit)
        assert outcome.published == 0

    assert committed == 20
    holder["now"] = holder["now"] + timedelta(seconds=10)
    detector = OutboxStallDetector(store, clock=lambda: holder["now"], stall_seconds=5)
    assert detector.report()["stalled"] == 20

    broker.set_available(True)
    holder["now"] = holder["now"] + timedelta(seconds=1)
    replay = publisher.replay_backlog()
    assert replay.fully_drained
    assert replay.published == 20
    assert replay.dead_lettered == 0

    topic = "lengeas.development.economy.v1"
    log = broker.log(topic)
    assert len(log) == 20
    assert len({stored.event_id for stored, _ in log}) == 20
    for player_batch in range(5):
        key = f"game_1:player-{player_batch}"
        ordered = [stored for stored, delivery in log if delivery.key == key]
        assert [record.payload["transaction_id"] for record in ordered] == [
            f"t-{player_batch}-{index}" for index in range(4)
        ]

    second_pass = publisher.publish_pending()
    assert second_pass.pending == 0
    assert second_pass.published == 0
    assert len(broker.log(topic)) == 20


def test_failure_partial_outage_does_not_dead_letter_the_backlog() -> None:
    """An outage that recovers mid-backlog leaves no dead letters and no gaps."""
    store = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    holder = {"now": NOW}
    publisher = OutboxPublisher(
        store, broker, clock=lambda: holder["now"], policy=OutboxPolicy(batch_limit=3)
    )
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id="corr-1",
        events=[
            ("quest.started.v1", {"quest_id": f"quest-{index}", "definition_digest": DIGEST})
            for index in range(9)
        ],
        occurred_at=NOW,
        store=store,
    )
    broker.set_available(False)
    assert publisher.publish_pending().released == 3

    broker.set_available(True)
    holder["now"] = holder["now"] + timedelta(seconds=1)
    outcome = publisher.replay_backlog()
    assert outcome.fully_drained
    assert outcome.published == 9
    assert outcome.dead_lettered == 0
    assert len(broker.log("lengeas.development.quest.v1")) == 9
    assert [record.event_id for record in created] == [
        stored.event_id for stored, _ in broker.log("lengeas.development.quest.v1")
    ]
