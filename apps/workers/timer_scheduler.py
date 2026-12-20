"""Timer scheduler and firing Celery tasks on the canonical app."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from apps.workers.celery_app import celery_app
from packages.domain.timers import TimerScheduler

_composition: dict[str, Any] = {}


def configure_timer_scheduler(
    store: Any,
    leases: Any,
    fired_keys: Any,
    *,
    clock: Callable[[], Any],
    fire_handler: Callable[[Any], Any] | None = None,
    scan_limit: int = 500,
    lease_seconds: int = 30,
    dispatcher: Callable[[Any], None] | None = None,
) -> None:
    """Wire the durable timer store, lease store, and firing handler."""
    _composition.update(
        store=store,
        leases=leases,
        fired_keys=fired_keys,
        clock=clock,
        fire_handler=fire_handler,
        scan_limit=scan_limit,
        lease_seconds=lease_seconds,
        dispatcher=dispatcher,
    )


def _scheduler() -> TimerScheduler:
    try:
        return TimerScheduler(
            _composition["store"],
            _composition["leases"],
            _composition["fired_keys"],
            clock=_composition["clock"],
            scan_limit=int(_composition.get("scan_limit", 500)),
            lease_seconds=int(_composition.get("lease_seconds", 30)),
            dispatcher=_composition.get("dispatcher"),
        )
    except KeyError as error:
        raise RuntimeError("timer_scheduler_unconfigured") from error


def _fire_handler() -> Callable[[Any], Any]:
    handler = _composition.get("fire_handler")
    if not callable(handler):
        raise RuntimeError("timer_fire_handler_invalid")
    return cast(Callable[[Any], Any], handler)


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.timers.scan",
    queue="critical",
    max_retries=1,
    retry_backoff=True,
    soft_time_limit=20,
    time_limit=30,
)
def scan_timers(self: Any) -> dict[str, Any]:
    """Beat-driven partition scan; only the lease holder dispatches fires."""
    del self
    outcome = _scheduler().scan()
    return {
        "scanned": outcome.scanned,
        "dispatched": outcome.dispatched,
        "skipped_busy": outcome.skipped_busy,
        "cancelled": outcome.cancelled,
        "overflow_aggregated": outcome.overflow_aggregated,
    }


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.timers.fire",
    queue="critical",
    max_retries=5,
    retry_backoff=True,
    soft_time_limit=30,
    time_limit=45,
)
def fire_timer(self: Any, timer_id: str, scheduled_due_at: str) -> dict[str, Any]:
    """Fire one timer occurrence under its stable firing key.

    The firing key `<timer_id>:<scheduled_due_at>` is the idempotency
    boundary: repeated delivery of this task can never fire the action
    twice. The composed store and fired-key set enforce it.
    """
    del self
    from datetime import datetime

    try:
        store = _composition["store"]
    except KeyError as error:
        raise RuntimeError("timer_scheduler_unconfigured") from error
    timer = store.record(timer_id)
    if timer is None:
        raise RuntimeError("timer_not_found")
    due_at = datetime.fromisoformat(scheduled_due_at.replace("Z", "+00:00"))
    outcome = _scheduler().fire(timer, due_at, _fire_handler())
    return {
        "timer_id": outcome.timer_id,
        "firing_key": outcome.firing_key,
        "status": outcome.status,
        "lateness_seconds": outcome.lateness_seconds,
        "result": outcome.action_result,
    }
