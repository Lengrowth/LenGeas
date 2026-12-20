"""Property tests: outbox replay never duplicates broker records."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from packages.domain.ids import new_uuid7
from packages.domain.outbox import (
    InMemoryEventBroker,
    InMemoryOutboxStore,
    OutboxEvent,
    OutboxPolicy,
    OutboxPublisher,
    commit_actions,
)

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
DIGEST = "b" * 64


@st.composite
def crash_points(draw: st.DrawFn) -> tuple[int, ...]:
    count = draw(st.integers(min_value=1, max_value=6))
    points = draw(st.lists(st.integers(min_value=0, max_value=count), min_size=0, max_size=count))
    return tuple(sorted(points) + [count])


@given(
    events_per_batch=st.integers(min_value=1, max_value=12),
    crash_points=crash_points(),
)
@settings(max_examples=50, deadline=None)
def test_outbox_property_backlog_replay_delivers_each_event_exactly_once(
    events_per_batch: int, crash_points: tuple[int, ...]
) -> None:
    store = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id="corr-1",
        events=[
            ("economy.action_committed.v1", {"transaction_id": f"t-{index}"})
            for index in range(events_per_batch)
        ],
        occurred_at=NOW,
        store=store,
    )
    holder = {"now": NOW}
    policy = OutboxPolicy(
        lease_seconds=1,
        retry_backoff_seconds=0,
        stall_seconds=1,
    )
    for point in crash_points:
        # Crash: broker accepts everything leased, store marks nothing.
        leases = store.lease_pending(now=holder["now"], limit=5, lease_seconds=1)
        for lease in leases:
            broker.publish(
                lease.event.topic("development"),
                lease.event.partition_key(),
                lease.event,
                policy.producer_id,
            )
        holder["now"] = holder["now"] + timedelta(seconds=2)
        del point
    publisher = OutboxPublisher(store, broker, clock=lambda: holder["now"], policy=policy)
    outcome = publisher.replay_backlog()
    assert outcome.fully_drained
    topic = "lengeas.development.economy.v1"
    published_ids = [stored.event_id for stored in broker.records(topic, key="game_1:player-1")]
    assert published_ids == [record.event_id for record in created]
    assert len(published_ids) == len(set(published_ids))
    for record in created:
        delivery = store.delivery(record.event_id)
        assert delivery is not None
        assert delivery.topic == topic


@given(seed=st.integers(min_value=0, max_value=2**32 - 1))
@settings(max_examples=25, deadline=None)
def test_outbox_property_partition_order_is_preserved_per_key(seed: int) -> None:
    import random

    store = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    rng = random.Random(seed)
    players = [f"player-{index}" for index in range(3)]
    appended: list[OutboxEvent] = []
    for index in range(30):
        player = rng.choice(players)
        record = OutboxEvent(
            new_uuid7(),
            "inventory.item_history.v1",
            NOW + timedelta(milliseconds=index),
            "runtime",
            "studio-1",
            "game_1",
            player,
            DIGEST,
            f"corr-{index}",
            {"item_id": "item-1", "player_id": player, "delta": 1},
        )
        assert store.append(record, created_at=record.occurred_at)
        appended.append(record)
    holder = {"now": NOW + timedelta(seconds=1)}
    publisher = OutboxPublisher(
        store,
        broker,
        clock=lambda: holder["now"],
        policy=OutboxPolicy(lease_seconds=1, stall_seconds=1),
    )
    assert publisher.replay_backlog().fully_drained
    for player in players:
        order = [
            stored.occurred_at
            for stored in broker.records("lengeas.development.inventory.v1", key=f"game_1:{player}")
        ]
        assert order == sorted(order)
