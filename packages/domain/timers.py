"""Timer scheduling, firing-key idempotency, leases, and catch-up plans.

The scheduler scans due timer partitions, claims a Valkey lease per
timer, and emits fire tasks whose idempotency key is the stable firing
key ``<timer_id>:<scheduled_due_at>``. Repeated delivery of a fire task
can never fire the associated action twice. Recurring timers compute the
next due time from the scheduled time, never from worker completion.
Offline catch-up is bounded by the definition's maximum elapsed window
and maximum firings; overflow aggregates into one action when the
handler supports aggregation.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from packages.domain.ids import new_uuid7

FIRING_KEY_SEPARATOR = ":"
STATUS_SCHEDULED = "scheduled"
STATUS_FIRED = "fired"
STATUS_CANCELLED = "cancelled"
TIMER_DUE_SLO_SECONDS = 30.0


class TimerError(ValueError):
    """A timer operation violated its schedule, lease, or firing contract."""


def firing_key(timer_id: str, scheduled_due_at: datetime) -> str:
    """The stable firing key: repeated delivery cannot fire twice."""
    if not timer_id:
        raise TimerError("timer_id_required")
    normalized = scheduled_due_at.astimezone(UTC) if scheduled_due_at.tzinfo else scheduled_due_at
    return f"{timer_id}{FIRING_KEY_SEPARATOR}{normalized.isoformat()}"


@dataclass(frozen=True, slots=True)
class CatchUpPolicy:
    """Definition-stated bounds for offline timer catch-up."""

    max_elapsed_ms: int
    max_firings: int
    aggregate: bool = False

    def __post_init__(self) -> None:
        if self.max_elapsed_ms < 0:
            raise TimerError("catch_up_window_invalid")
        if self.max_firings < 1:
            raise TimerError("catch_up_firings_invalid")


@dataclass(frozen=True, slots=True)
class TimerRecord:
    timer_id: str
    studio_id: str
    game_id: str
    player_id: str
    action_id: str
    due_at: datetime
    created_at: datetime
    status: str = STATUS_SCHEDULED
    recurrence_ms: int | None = None
    catch_up: CatchUpPolicy | None = None
    payload: Mapping[str, Any] | None = None
    traceparent: str | None = None

    def __post_init__(self) -> None:
        if not self.timer_id or not self.studio_id or not self.game_id or not self.player_id:
            raise TimerError("timer_scope_required")
        if not self.action_id:
            raise TimerError("timer_action_required")
        if self.recurrence_ms is not None and self.recurrence_ms <= 0:
            raise TimerError("timer_recurrence_invalid")

    def next_due_at(self) -> datetime:
        """Recurring timers advance from the scheduled time, not completion."""
        if self.recurrence_ms is None:
            raise TimerError("timer_not_recurring")
        return self.due_at + timedelta(milliseconds=self.recurrence_ms)

    def with_due_at(self, due_at: datetime) -> TimerRecord:
        return replace(self, due_at=due_at)


@dataclass(frozen=True, slots=True)
class FireTask:
    timer_id: str
    action_id: str
    firing_key: str
    scheduled_due_at: datetime
    dispatched_at: datetime
    aggregate_firings: int = 1
    payload: Mapping[str, Any] | None = None
    traceparent: str | None = None


@dataclass(frozen=True, slots=True)
class ScanOutcome:
    scanned: int
    dispatched: int
    skipped_busy: int
    cancelled: int
    overflow_aggregated: int


class LeaseStore(Protocol):
    def claim(self, key: str, *, now: datetime, lease_seconds: int) -> str | None: ...
    def release(self, key: str, token: str) -> None: ...
    def held(self, key: str) -> bool: ...


class InMemoryLeaseStore:
    """Valkey-shaped lease store: set-if-absent with expiry."""

    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._leases: dict[str, tuple[str, datetime]] = {}

    def claim(self, key: str, *, now: datetime, lease_seconds: int) -> str | None:
        with self._lock:
            existing = self._leases.get(key)
            if existing is not None and existing[1] > now:
                return None
            token = new_uuid7()
            self._leases[key] = (token, now + timedelta(seconds=lease_seconds))
            return token

    def release(self, key: str, token: str) -> None:
        with self._lock:
            existing = self._leases.get(key)
            if existing is None or existing[0] != token:
                raise TimerError("lease_not_held")
            del self._leases[key]

    def held(self, key: str) -> bool:
        with self._lock:
            existing = self._leases.get(key)
            return existing is not None and existing[1] > self._clock()


class FiredKeyStore(Protocol):
    def record_once(self, key: str) -> bool: ...


class InMemoryFiredKeyStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._fired: set[str] = set()

    def record_once(self, key: str) -> bool:
        with self._lock:
            if key in self._fired:
                return False
            self._fired.add(key)
            return True


class TimerStore(Protocol):
    def schedule(self, record: TimerRecord) -> None: ...
    def due(self, *, now: datetime, limit: int) -> tuple[TimerRecord, ...]: ...
    def mark_fired(self, timer_id: str, *, now: datetime, next_due_at: datetime | None) -> None: ...
    def cancel(self, timer_id: str, *, now: datetime, reason: str) -> None: ...
    def record(self, timer_id: str) -> TimerRecord | None: ...
    def reschedule(self, timer_id: str, due_at: datetime) -> None: ...


class InMemoryTimerStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._timers: dict[str, TimerRecord] = {}
        self._cancellations: dict[str, str] = {}

    def schedule(self, record: TimerRecord) -> None:
        with self._lock:
            if record.timer_id in self._timers:
                raise TimerError("timer_already_scheduled")
            self._timers[record.timer_id] = record

    def due(self, *, now: datetime, limit: int) -> tuple[TimerRecord, ...]:
        with self._lock:
            candidates = [
                timer
                for timer in self._timers.values()
                if timer.status == STATUS_SCHEDULED and timer.due_at <= now
            ]
            candidates.sort(key=lambda timer: (timer.due_at, timer.timer_id))
            return tuple(candidates[:limit])

    def mark_fired(self, timer_id: str, *, now: datetime, next_due_at: datetime | None) -> None:
        with self._lock:
            timer = self._timers.get(timer_id)
            if timer is None:
                raise TimerError("timer_not_found")
            if timer.status == STATUS_CANCELLED:
                raise TimerError("timer_cancelled")
            if next_due_at is None:
                self._timers[timer_id] = replace(timer, status=STATUS_FIRED)
            else:
                self._timers[timer_id] = replace(timer, due_at=next_due_at, status=STATUS_SCHEDULED)
            del now

    def cancel(self, timer_id: str, *, now: datetime, reason: str) -> None:
        with self._lock:
            timer = self._timers.get(timer_id)
            if timer is None:
                raise TimerError("timer_not_found")
            if timer.status == STATUS_CANCELLED:
                raise TimerError("timer_already_cancelled")
            self._timers[timer_id] = replace(timer, status=STATUS_CANCELLED)
            self._cancellations[timer_id] = reason
            del now

    def cancellation_reason(self, timer_id: str) -> str | None:
        with self._lock:
            return self._cancellations.get(timer_id)

    def record(self, timer_id: str) -> TimerRecord | None:
        with self._lock:
            return self._timers.get(timer_id)

    def reschedule(self, timer_id: str, due_at: datetime) -> None:
        with self._lock:
            timer = self._timers.get(timer_id)
            if timer is None:
                raise TimerError("timer_not_found")
            self._timers[timer_id] = replace(timer, due_at=due_at, status=STATUS_SCHEDULED)


@dataclass(frozen=True, slots=True)
class CatchUpPlan:
    firings: tuple[datetime, ...]
    aggregated: bool
    overflow: int
    window_start: datetime
    window_end: datetime


def plan_catch_up(timer: TimerRecord, *, from_time: datetime, to_time: datetime) -> CatchUpPlan:
    """Bounded catch-up: the definition's window and firing caps bind.

    The current due occurrence always fires once. A declared policy
    bounds how many *missed* recurring occurrences catch up and how far
    back the window reaches; overflow beyond the cap is counted and,
    with ``aggregate``, replaced by one aggregated action.
    """
    if to_time < from_time:
        raise TimerError("catch_up_window_invalid")
    if timer.recurrence_ms is None:
        one_shot: list[datetime] = [timer.due_at] if timer.due_at <= to_time else []
        return CatchUpPlan(tuple(one_shot), False, 0, from_time, to_time)
    step = timedelta(milliseconds=timer.recurrence_ms)
    missed: list[datetime] = []
    cursor = timer.due_at
    while cursor <= to_time:
        missed.append(cursor)
        cursor = cursor + step
    if timer.catch_up is None:
        # No declared catch-up: fire the current due occurrence only and
        # let the recurrence resume from the next future slot.
        overflow = max(len(missed) - 1, 0)
        return CatchUpPlan((timer.due_at,), False, overflow, from_time, to_time)
    policy = timer.catch_up
    window_start = max(timer.due_at, to_time - timedelta(milliseconds=policy.max_elapsed_ms))
    within_window = [occurrence for occurrence in missed if occurrence >= window_start]
    if len(within_window) <= policy.max_firings:
        overflow = len(missed) - len(within_window)
        return CatchUpPlan(tuple(within_window), False, overflow, window_start, to_time)
    overflow = len(missed) - policy.max_firings
    if policy.aggregate:
        # One aggregated action covers the whole bounded window.
        return CatchUpPlan(tuple(within_window[:1]), True, overflow, window_start, to_time)
    bounded = tuple(within_window[: policy.max_firings])
    return CatchUpPlan(bounded, False, overflow, window_start, to_time)


@dataclass(frozen=True, slots=True)
class FireOutcome:
    timer_id: str
    firing_key: str
    status: str  # "fired" | "duplicate" | "cancelled"
    lateness_seconds: float
    action_result: Any = None


class TimerScheduler:
    """Partition scan + lease claim + fire dispatch with due-time SLO tracking.

    ``scan`` only *dispatches* fire tasks (at least once); the stable
    firing key is consumed by ``fire`` when the firing worker executes
    the action. Duplicate dispatch or delivery is therefore always a
    no-op at execution time.
    """

    def __init__(
        self,
        store: TimerStore,
        leases: LeaseStore,
        fired_keys: FiredKeyStore,
        *,
        clock: Callable[[], datetime],
        scan_limit: int = 500,
        lease_seconds: int = 30,
        slo_seconds: float = TIMER_DUE_SLO_SECONDS,
        dispatcher: Callable[[FireTask], None] | None = None,
        event_sink: Callable[[str, TimerRecord, Mapping[str, Any]], None] | None = None,
    ) -> None:
        self._store = store
        self._leases = leases
        self._fired_keys = fired_keys
        self._clock = clock
        self._scan_limit = scan_limit
        self._lease_seconds = lease_seconds
        self._slo_seconds = slo_seconds
        self._dispatch = dispatcher
        self._events = event_sink or (lambda _type, _timer, _payload: None)
        self.dispatched: list[FireTask] = []
        self._lateness: list[float] = []
        self._lock = threading.RLock()

    def _emit(self, task: FireTask) -> None:
        if self._dispatch is not None:
            self._dispatch(task)
        else:
            self.dispatched.append(task)

    def scan(self) -> ScanOutcome:
        """One scheduler pass; only the lease holder dispatches fire tasks."""
        now = self._clock()
        due = self._store.due(now=now, limit=self._scan_limit)
        dispatched = skipped = cancelled = aggregated = 0
        for timer in due:
            token = self._leases.claim(timer.timer_id, now=now, lease_seconds=self._lease_seconds)
            if token is None:
                skipped += 1
                continue
            if timer.status == STATUS_CANCELLED:
                cancelled += 1
                self._leases.release(timer.timer_id, token)
                continue
            plan = plan_catch_up(timer, from_time=timer.due_at, to_time=now)
            for occurrence in plan.firings:
                self._emit(
                    FireTask(
                        timer.timer_id,
                        timer.action_id,
                        firing_key(timer.timer_id, occurrence),
                        occurrence,
                        now,
                        aggregate_firings=len(plan.firings) if plan.aggregated else 1,
                        payload=timer.payload,
                        traceparent=timer.traceparent,
                    )
                )
                dispatched += 1
                if plan.aggregated:
                    aggregated += 1
            if timer.recurrence_ms is not None:
                # Recurrence advances from the scheduled time; a timer that
                # was offline resumes at its next future occurrence, with the
                # bounded catch-up plan accounting for everything skipped.
                step = timedelta(milliseconds=timer.recurrence_ms)
                last = plan.firings[-1] if plan.firings else timer.due_at
                next_due = last + step
                while next_due <= now:
                    next_due = next_due + step
                self._store.mark_fired(timer.timer_id, now=now, next_due_at=next_due)
            else:
                self._store.mark_fired(timer.timer_id, now=now, next_due_at=None)
            self._leases.release(timer.timer_id, token)
        return ScanOutcome(len(due), dispatched, skipped, cancelled, aggregated)

    def fire(
        self,
        timer: TimerRecord,
        scheduled_due_at: datetime,
        handler: Callable[[TimerRecord], Any] | None = None,
    ) -> FireOutcome:
        """Fire one occurrence under the stable firing key.

        When a handler is supplied it runs only for a first-time firing;
        duplicates and cancelled timers never invoke it.
        """
        now = self._clock()
        key = firing_key(timer.timer_id, scheduled_due_at)
        if timer.status == STATUS_CANCELLED:
            return FireOutcome(timer.timer_id, key, "cancelled", 0.0)
        if not self._fired_keys.record_once(key):
            return FireOutcome(timer.timer_id, key, "duplicate", 0.0)
        lateness = max((now - scheduled_due_at).total_seconds(), 0.0)
        with self._lock:
            self._lateness.append(lateness)
        result = handler(timer) if handler is not None else None
        self._events("timer.fired.v1", timer, {"firing_key": key, "action_id": timer.action_id})
        return FireOutcome(timer.timer_id, key, "fired", lateness, result)

    def slo_report(self) -> dict[str, Any]:
        with self._lock:
            samples = list(self._lateness)
        if not samples:
            return {"within_slo": 0, "total": 0, "p99_lateness_seconds": 0.0, "slo_met": True}
        ordered = sorted(samples)
        p99 = ordered[min(len(ordered) - 1, int(0.99 * len(ordered)))]
        within = sum(1 for sample in samples if sample <= self._slo_seconds)
        return {
            "within_slo": within,
            "total": len(samples),
            "p99_lateness_seconds": p99,
            "slo_met": within / len(samples) >= 0.999,
        }


def cancel_timer(store: TimerStore, timer_id: str, *, now: datetime, reason: str) -> TimerRecord:
    current = store.record(timer_id)
    if current is None:
        raise TimerError("timer_not_found")
    store.cancel(timer_id, now=now, reason=reason)
    updated = store.record(timer_id)
    assert updated is not None
    return updated
