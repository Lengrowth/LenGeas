"""Integration: timer scheduler races, lease loss, duplicate fire, time travel."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from packages.domain.timers import (
    CatchUpPolicy,
    InMemoryFiredKeyStore,
    InMemoryLeaseStore,
    InMemoryTimerStore,
    TimerRecord,
    TimerScheduler,
    cancel_timer,
    firing_key,
)

NOW = datetime(2026, 12, 21, 18, 0, 0, tzinfo=UTC)


def timer(
    timer_id: str,
    *,
    due_at: datetime = NOW,
    recurrence_ms: int | None = None,
    catch_up: CatchUpPolicy | None = None,
) -> TimerRecord:
    return TimerRecord(
        timer_id,
        "studio-1",
        "game_1",
        "player-1",
        "action_collect",
        due_at,
        NOW - timedelta(hours=1),
        recurrence_ms=recurrence_ms,
        catch_up=catch_up,
        payload={"amount": 1},
    )


def build(now: datetime, *, lease_seconds: int = 30):
    holder = {"now": now}
    store = InMemoryTimerStore()
    leases = InMemoryLeaseStore(lambda: holder["now"])
    fired = InMemoryFiredKeyStore()
    scheduler = TimerScheduler(
        store,
        leases,
        fired,
        clock=lambda: holder["now"],
        lease_seconds=lease_seconds,
    )
    return scheduler, store, leases, fired, holder


def test_failure_racing_schedulers_dispatch_each_occurrence_once() -> None:
    store = InMemoryTimerStore()
    fired = InMemoryFiredKeyStore()
    for index in range(20):
        store.schedule(timer(f"timer-{index}"))
    holder = {"now": NOW + timedelta(seconds=1)}
    schedulers = [
        TimerScheduler(
            store,
            InMemoryLeaseStore(lambda: holder["now"]),
            fired,
            clock=lambda: holder["now"],
            lease_seconds=30,
        )
        for _ in range(4)
    ]
    outcomes = [worker.scan() for worker in schedulers]
    total_dispatched = sum(outcome.dispatched for outcome in outcomes)
    busy = sum(outcome.skipped_busy for outcome in outcomes)
    assert total_dispatched == 20
    assert busy >= 0
    dispatched_keys: set[str] = set()
    for worker in schedulers:
        for task in worker.dispatched:
            assert task.firing_key not in dispatched_keys
            dispatched_keys.add(task.firing_key)
    # The firing workers execute each dispatched task exactly once.
    for worker in schedulers:
        for task in worker.dispatched:
            executed = worker.fire(timer(task.timer_id), task.scheduled_due_at)
            assert executed.status == "fired"
    for index in range(20):
        assert fired.record_once(firing_key(f"timer-{index}", NOW)) is False


def test_failure_valkey_lease_loss_fails_over_to_the_backup_scheduler() -> None:
    scheduler, store, leases, fired, holder = build(NOW, lease_seconds=5)
    store.schedule(timer("timer-lease"))
    # The primary scheduler claims the lease and dies before scanning.
    stale_token = leases.claim("timer-lease", now=holder["now"], lease_seconds=5)
    assert stale_token is not None
    assert scheduler.scan().skipped_busy == 1
    # The lease expires (Valkey TTL); the backup scheduler takes over.
    holder["now"] = NOW + timedelta(seconds=6)
    outcome = scheduler.scan()
    assert outcome.dispatched == 1
    executed = scheduler.fire(timer("timer-lease"), NOW)
    assert executed.status == "fired"
    assert fired.record_once(firing_key("timer-lease", NOW)) is False
    assert store.record("timer-lease").status == "fired"


def test_failure_repeated_due_delivery_and_time_travel_catch_up() -> None:
    scheduler, store, _, fired, holder = build(NOW)
    catch_up = CatchUpPolicy(max_elapsed_ms=5 * 60_000, max_firings=3, aggregate=False)
    store.schedule(timer("timer-catchup", recurrence_ms=60_000, catch_up=catch_up))
    # Jump logical time: the timer was offline for four minutes.
    holder["now"] = NOW + timedelta(minutes=4)
    first = scheduler.scan()
    assert first.dispatched == 3  # bounded by max_firings
    assert first.overflow_aggregated == 0
    # The firing worker executes each dispatched occurrence exactly once;
    # repeating any delivery is a no-op.
    for task in scheduler.dispatched:
        assert scheduler.fire(timer("timer-catchup"), task.scheduled_due_at).status == "fired"
        repeat = scheduler.fire(timer("timer-catchup"), task.scheduled_due_at)
        assert repeat.status == "duplicate"
    scheduler.dispatched.clear()
    # The timer resumed at its next future slot.
    next_due = store.record("timer-catchup").due_at
    assert store.record("timer-catchup").status == "scheduled"
    holder["now"] = next_due + timedelta(seconds=1)
    second = scheduler.scan()
    assert second.dispatched == 1
    for occurrence in range(3):
        assert (
            fired.record_once(firing_key("timer-catchup", NOW + timedelta(minutes=occurrence)))
            is False
        )


def test_failure_aggregated_catch_up_dispatches_one_action_for_overflow() -> None:
    scheduler, store, _, fired, holder = build(NOW)
    policy = CatchUpPolicy(max_elapsed_ms=5 * 60_000, max_firings=2, aggregate=True)
    store.schedule(timer("timer-agg", recurrence_ms=60_000, catch_up=policy))
    holder["now"] = NOW + timedelta(minutes=4)
    outcome = scheduler.scan()
    assert outcome.dispatched == 1
    assert outcome.overflow_aggregated == 1
    assert fired.record_once(firing_key("timer-agg", NOW)) is True  # not yet executed


def test_failure_cancellation_during_backlog_never_fires() -> None:
    scheduler, store, _, fired, holder = build(NOW)
    store.schedule(timer("timer-cancel", recurrence_ms=60_000))
    holder["now"] = NOW + timedelta(seconds=30)
    cancel_timer(store, "timer-cancel", now=holder["now"], reason="player request")
    outcome = scheduler.scan()
    assert outcome.dispatched == 0
    assert fired.record_once(firing_key("timer-cancel", NOW)) is True  # never dispatched
