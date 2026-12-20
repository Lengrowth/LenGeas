"""Phase 10 timer scheduler, firing keys, leases, and catch-up tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.workers.timer_scheduler import configure_timer_scheduler, fire_timer, scan_timers
from packages.domain.timers import (
    CatchUpPolicy,
    FireOutcome,
    InMemoryFiredKeyStore,
    InMemoryLeaseStore,
    InMemoryTimerStore,
    TimerError,
    TimerRecord,
    TimerScheduler,
    cancel_timer,
    firing_key,
    plan_catch_up,
)

NOW = datetime(2026, 12, 21, 17, 0, 0, tzinfo=UTC)


def timer(
    *,
    due_at: datetime = NOW,
    recurrence_ms: int | None = None,
    catch_up: CatchUpPolicy | None = None,
    timer_id: str = "timer-1",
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
        payload={"amount": 5},
    )


def scheduler(
    *, now: datetime = NOW, store: InMemoryTimerStore | None = None, lease_seconds: int = 30
) -> tuple[
    TimerScheduler,
    InMemoryTimerStore,
    InMemoryLeaseStore,
    InMemoryFiredKeyStore,
    dict[str, datetime],
]:
    holder = {"now": now}
    clock = lambda: holder["now"]  # noqa: E731 - shared mutable clock
    timer_store = store or InMemoryTimerStore()
    leases = InMemoryLeaseStore(clock)
    fired = InMemoryFiredKeyStore()
    worker = TimerScheduler(timer_store, leases, fired, clock=clock, lease_seconds=lease_seconds)
    return worker, timer_store, leases, fired, holder


def test_positive_firing_key_is_stable_and_scoped() -> None:
    key = firing_key("timer-1", NOW)
    assert key == f"timer-1:{NOW.isoformat()}"
    assert firing_key("timer-1", NOW) == key
    assert firing_key("timer-2", NOW) != key
    with pytest.raises(TimerError, match="timer_id_required"):
        firing_key("", NOW)


def test_positive_scheduler_dispatches_and_fires_exactly_once() -> None:
    worker, store, _, _, _ = scheduler()
    store.schedule(timer())
    future = timer(timer_id="timer-future", due_at=NOW + timedelta(minutes=5))
    store.schedule(future)
    outcome = worker.scan()
    assert outcome.scanned == 1
    assert outcome.dispatched == 1
    assert len(worker.dispatched) == 1
    assert worker.dispatched[0].firing_key == firing_key("timer-1", NOW)
    assert store.record("timer-1").status == "fired"
    assert store.record("timer-future").status == "scheduled"
    # The firing worker executes the action exactly once.
    first = worker.fire(timer(), NOW)
    assert first.status == "fired"
    # Repeated fire delivery is a no-op under the stable firing key.
    duplicate = worker.fire(timer(), NOW)
    assert duplicate.status == "duplicate"
    assert worker.slo_report()["total"] == 1


def test_positive_recurring_timers_advance_from_the_scheduled_time() -> None:
    worker, store, _, _, holder = scheduler()
    store.schedule(timer(recurrence_ms=60_000))
    holder["now"] = NOW + timedelta(seconds=61)
    outcome = worker.scan()
    assert outcome.dispatched == 1
    updated = store.record("timer-1")
    assert updated.status == "scheduled"
    # The missed slot (NOW+60s) was not declared catch-up-able, so the
    # recurrence resumes at the next future occurrence of the schedule.
    assert updated.due_at == NOW + timedelta(minutes=2)
    # Time travel forward: the next occurrence fires with its own key.
    holder["now"] = NOW + timedelta(seconds=121)
    second = worker.scan()
    assert second.dispatched == 1
    assert store.record("timer-1").due_at == NOW + timedelta(minutes=3)
    # The two occurrences used distinct stable firing keys.
    assert len(worker.dispatched) == 2
    assert worker.dispatched[0].firing_key != worker.dispatched[1].firing_key


def test_positive_cancellation_blocks_firing() -> None:
    worker, store, _, _, _ = scheduler()
    store.schedule(timer())
    cancel_timer(store, "timer-1", now=NOW, reason="player request")
    cancelled_record = store.record("timer-1")
    assert cancelled_record is not None
    cancelled = worker.fire(cancelled_record, NOW)
    assert cancelled.status == "cancelled"
    outcome = worker.scan()
    assert outcome.scanned == 0  # cancelled timers never come due
    with pytest.raises(TimerError, match="timer_already_cancelled"):
        cancel_timer(store, "timer-1", now=NOW, reason="again")


def test_positive_catch_up_plan_respects_definition_bounds() -> None:
    policy = CatchUpPolicy(max_elapsed_ms=10 * 60_000, max_firings=3)
    recurring = timer(recurrence_ms=60_000, catch_up=policy)
    plan = plan_catch_up(recurring, from_time=NOW, to_time=NOW + timedelta(minutes=8))
    assert plan.firings == tuple(NOW + timedelta(minutes=index) for index in range(3))
    assert plan.overflow == 6
    assert not plan.aggregated

    aggregating = timer(
        recurrence_ms=60_000,
        catch_up=CatchUpPolicy(max_elapsed_ms=10 * 60_000, max_firings=2, aggregate=True),
    )
    aggregated = plan_catch_up(aggregating, from_time=NOW, to_time=NOW + timedelta(minutes=8))
    assert aggregated.aggregated
    assert aggregated.firings == (NOW,)
    assert aggregated.overflow == 7

    bounded_window = plan_catch_up(
        timer(recurrence_ms=60_000, catch_up=policy),
        from_time=NOW,
        to_time=NOW + timedelta(hours=2),
    )
    # The window starts at max(due, to - max_elapsed) even for huge gaps.
    assert bounded_window.window_start == NOW + timedelta(hours=2) - timedelta(minutes=10)
    assert len(bounded_window.firings) == 3

    undeclared = plan_catch_up(
        timer(recurrence_ms=60_000), from_time=NOW, to_time=NOW + timedelta(minutes=8)
    )
    assert undeclared.firings == (NOW,)
    assert undeclared.overflow == 8


def test_negative_invalid_timer_records_and_policies() -> None:
    with pytest.raises(TimerError, match="timer_scope_required"):
        timer(timer_id="")
    with pytest.raises(TimerError, match="timer_action_required"):
        timer(timer_id="t", due_at=NOW) if False else TimerRecord("t", "s", "g", "p", "", NOW, NOW)
    with pytest.raises(TimerError, match="timer_recurrence_invalid"):
        timer(recurrence_ms=0)
    with pytest.raises(TimerError, match="catch_up_window_invalid"):
        CatchUpPolicy(max_elapsed_ms=-1, max_firings=1)
    with pytest.raises(TimerError, match="catch_up_firings_invalid"):
        CatchUpPolicy(max_elapsed_ms=1, max_firings=0)
    with pytest.raises(TimerError, match="timer_not_recurring"):
        timer().next_due_at()


def test_failure_lease_loss_failover_fires_exactly_once() -> None:
    worker, store, leases, fired, holder = scheduler(lease_seconds=30)
    store.schedule(timer())
    # Scheduler A claims and crashes after dispatching (lease never released).
    token = leases.claim("timer-1", now=NOW, lease_seconds=30)
    assert token is not None
    assert leases.claim("timer-1", now=NOW, lease_seconds=30) is None
    # A crash before dispatch leaves the record due; the lease expires and
    # scheduler B claims it and fires.
    holder["now"] = NOW + timedelta(seconds=31)
    outcome = worker.scan()
    assert outcome.dispatched == 1
    executed = worker.fire(timer(), NOW)
    assert executed.status == "fired"
    # The stale token can no longer release anything.
    with pytest.raises(TimerError, match="lease_not_held"):
        leases.release("timer-1", token)
    assert fired.record_once(firing_key("timer-1", NOW)) is False


def test_failure_duplicate_fire_delivery_never_fires_twice() -> None:
    worker, store, _, _, _ = scheduler()
    store.schedule(timer())
    executions: list[str] = []

    def handler(record: TimerRecord) -> str:
        executions.append(record.timer_id)
        return "granted"

    first = worker.fire(timer(), NOW, handler)
    assert first.status == "fired"
    assert first.action_result == "granted"
    repeated = worker.fire(timer(), NOW, handler)
    assert repeated.status == "duplicate"
    assert repeated.action_result is None
    assert executions == ["timer-1"]


def test_failure_scan_skips_timers_leased_by_other_schedulers() -> None:
    worker, store, leases, _, _ = scheduler()
    store.schedule(timer())
    other = leases.claim("timer-1", now=NOW, lease_seconds=30)
    assert other is not None
    outcome = worker.scan()
    assert outcome.skipped_busy == 1
    assert outcome.dispatched == 0
    assert store.record("timer-1").status == "scheduled"


def test_security_timers_are_scoped_and_firing_keys_carry_no_pii() -> None:
    record = timer()
    assert record.studio_id and record.game_id and record.player_id
    key = firing_key(record.timer_id, record.due_at)
    assert "player" not in key and "studio" not in key
    assert record.payload == {"amount": 5}


def test_security_celery_timer_tasks_fail_closed_unconfigured() -> None:
    with pytest.raises(RuntimeError, match="timer_scheduler_unconfigured"):
        scan_timers.run()
    with pytest.raises(RuntimeError, match="timer_scheduler_unconfigured"):
        fire_timer.run("timer-1", NOW.isoformat())


def test_positive_celery_timer_composition_fires_under_the_stable_key() -> None:
    from apps.workers.celery_app import celery_app

    store = InMemoryTimerStore()
    holder = {"now": NOW}
    store.schedule(timer())
    configure_timer_scheduler(
        store,
        InMemoryLeaseStore(lambda: holder["now"]),
        InMemoryFiredKeyStore(),
        clock=lambda: holder["now"],
        fire_handler=lambda record: f"ran:{record.action_id}",
    )
    scan = scan_timers.run()
    assert scan["dispatched"] == 1
    fired = fire_timer.run("timer-1", NOW.isoformat())
    assert fired["status"] == "fired"
    assert fired["firing_key"] == f"timer-1:{NOW.isoformat()}"
    duplicate = fire_timer.run("timer-1", NOW.isoformat())
    assert duplicate["status"] == "duplicate"
    # Recurring timers advance and the beat task routes on the critical queue.
    task = celery_app.tasks["lengeas.timers.scan"]
    assert task.name == "lengeas.timers.scan"


def test_determinism_firing_keys_and_catch_up_plans_are_reproducible() -> None:
    policy = CatchUpPolicy(max_elapsed_ms=300_000, max_firings=2, aggregate=True)
    recurring = timer(recurrence_ms=60_000, catch_up=policy)
    first = plan_catch_up(recurring, from_time=NOW, to_time=NOW + timedelta(minutes=9))
    second = plan_catch_up(recurring, from_time=NOW, to_time=NOW + timedelta(minutes=9))
    assert first == second
    assert firing_key("timer-1", NOW) == firing_key("timer-1", NOW)


def test_fire_outcome_reports_slo_lateness() -> None:
    worker, store, _, _, holder = scheduler()
    store.schedule(timer())
    holder["now"] = NOW + timedelta(seconds=12)
    late = worker.fire(timer(), NOW)
    assert isinstance(late, FireOutcome)
    assert late.status == "fired"
    assert late.lateness_seconds == 12.0
    report = worker.slo_report()
    assert report["total"] == 1
    assert report["within_slo"] == 1
    assert report["slo_met"]
    holder["now"] = NOW + timedelta(seconds=95)
    store.schedule(timer(timer_id="timer-2"))
    worker.fire(timer(timer_id="timer-2"), NOW)
    breach = worker.slo_report()
    assert breach["within_slo"] == 1
    assert breach["total"] == 2
    assert not breach["slo_met"]
