"""E2E: beat scans, firing workers, and exactly-once timer delivery."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from apps.workers.timer_scheduler import configure_timer_scheduler, fire_timer, scan_timers
from packages.domain.timers import (
    CatchUpPolicy,
    FireTask,
    InMemoryFiredKeyStore,
    InMemoryLeaseStore,
    InMemoryTimerStore,
    TimerRecord,
)

NOW = datetime(2026, 12, 21, 19, 0, 0, tzinfo=UTC)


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
        "action_produce",
        due_at,
        NOW - timedelta(hours=1),
        recurrence_ms=recurrence_ms,
        catch_up=catch_up,
    )


def drain_fire_tasks(store: InMemoryTimerStore) -> int:
    """The firing workers consume every dispatched fire task."""
    executed = 0
    for task in list(_dispatched):
        record = store.record(task.timer_id)
        if record is None:
            raise AssertionError(f"timer vanished: {task.timer_id}")
        outcome = fire_timer.run(task.timer_id, task.scheduled_due_at.isoformat())
        assert outcome["status"] in {"fired", "duplicate", "cancelled"}
        if outcome["status"] == "fired":
            executed += 1
    _dispatched.clear()
    return executed


_dispatched: list[FireTask] = []


def _capture(task: FireTask) -> None:
    _dispatched.append(task)


def test_e2e_timer_lifecycle_through_beat_scans_and_fire_tasks() -> None:
    store = InMemoryTimerStore()
    holder = {"now": NOW}
    fired_actions: list[str] = []

    configure_timer_scheduler(
        store,
        InMemoryLeaseStore(lambda: holder["now"]),
        InMemoryFiredKeyStore(),
        clock=lambda: holder["now"],
        fire_handler=lambda record: fired_actions.append(record.action_id) or "ok",
        dispatcher=_capture,
    )

    store.schedule(timer("one-shot", due_at=NOW))
    store.schedule(timer("recurring", due_at=NOW, recurrence_ms=120_000))
    store.schedule(
        timer(
            "catchup",
            due_at=NOW,
            recurrence_ms=60_000,
            catch_up=CatchUpPolicy(max_elapsed_ms=180_000, max_firings=2),
        )
    )

    # Beat tick 1: everything due now dispatches; the workers fire each once.
    holder["now"] = NOW + timedelta(seconds=2)
    tick = scan_timers.run()
    assert tick["dispatched"] == 3
    assert tick["cancelled"] == 0
    assert drain_fire_tasks(store) == 3
    assert fired_actions.count("action_produce") == 3
    assert store.record("one-shot").status == "fired"

    # A duplicate fire delivery for the one-shot is a reported no-op.
    duplicate = fire_timer.run("one-shot", NOW.isoformat())
    assert duplicate["status"] == "duplicate"
    assert fired_actions.count("action_produce") == 3

    # Beat tick 2 after four offline minutes: the undeclared recurring timer
    # resumes at its next future slot (one dispatch); the catch-up timer
    # fires its bounded plan (two dispatches within the declared window).
    holder["now"] = NOW + timedelta(minutes=4)
    offline_tick = scan_timers.run()
    assert offline_tick["dispatched"] == 3
    assert drain_fire_tasks(store) == 3
    assert store.record("recurring").status == "scheduled"
    assert store.record("catchup").status == "scheduled"
    assert fired_actions.count("action_produce") == 6

    # Nothing is due until the schedules advance.
    quiet = scan_timers.run()
    assert quiet["dispatched"] == 0
    assert drain_fire_tasks(store) == 0
    assert fired_actions.count("action_produce") == 6
