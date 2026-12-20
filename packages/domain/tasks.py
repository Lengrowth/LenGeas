"""Celery task idempotency records and the at-least-once execution model.

RabbitMQ redelivers when a worker dies without acknowledging, so every
value-sensitive task handler executes under a task-level idempotency
record. The record is reserved before the side effect and completed with
the result; a redelivery that finds a completed record replays the
stored result and never re-executes the handler. A reservation left
behind by a lost worker is claimable once its lease expires, which keeps
at-least-once delivery from becoming at-most-once execution.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

from packages.domain.ids import new_uuid7
from packages.domain.task_catalog import TaskCatalog, TaskSpec


class TaskError(ValueError):
    """A task execution violated its catalog, idempotency, or limit contract."""


RESERVED = "reserved"
COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class TaskReservation:
    attempt_id: str
    task_name: str
    idempotency_key: str
    status: str
    lease_expires_at: datetime
    result: Any = None
    attempts: int = 0
    claimed_now: bool = False


class TaskIdempotencyStore(Protocol):
    def reserve(
        self, task_name: str, idempotency_key: str, *, now: datetime, lease_seconds: int
    ) -> TaskReservation: ...
    def complete(
        self,
        task_name: str,
        idempotency_key: str,
        attempt_id: str,
        result: Any,
        *,
        now: datetime,
    ) -> None: ...
    def abandon(
        self, task_name: str, idempotency_key: str, attempt_id: str, *, now: datetime
    ) -> None: ...
    def reservation(self, task_name: str, idempotency_key: str) -> TaskReservation | None: ...


class InMemoryTaskIdempotencyStore:
    """Thread-safe idempotency records for at-least-once task execution."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[tuple[str, str], TaskReservation] = {}

    def reserve(
        self, task_name: str, idempotency_key: str, *, now: datetime, lease_seconds: int
    ) -> TaskReservation:
        key = (task_name, idempotency_key)
        with self._lock:
            existing = self._records.get(key)
            if existing is not None:
                if existing.status == COMPLETED:
                    return existing
                assert existing.lease_expires_at is not None
                if existing.lease_expires_at > now:
                    # Another worker holds a live reservation for this key.
                    return replace(existing, claimed_now=False)
            attempts = existing.attempts + 1 if existing is not None else 0
            reservation = TaskReservation(
                new_uuid7(),
                task_name,
                idempotency_key,
                RESERVED,
                now + timedelta(seconds=lease_seconds),
                None,
                attempts,
                True,
            )
            self._records[key] = reservation
            return reservation

    def complete(
        self,
        task_name: str,
        idempotency_key: str,
        attempt_id: str,
        result: Any,
        *,
        now: datetime,
    ) -> None:
        del now
        key = (task_name, idempotency_key)
        with self._lock:
            existing = self._records.get(key)
            if existing is None or existing.attempt_id != attempt_id:
                raise TaskError("task_reservation_not_held")
            self._records[key] = TaskReservation(
                attempt_id,
                task_name,
                idempotency_key,
                COMPLETED,
                existing.lease_expires_at,
                result,
                existing.attempts,
            )

    def abandon(
        self, task_name: str, idempotency_key: str, attempt_id: str, *, now: datetime
    ) -> None:
        key = (task_name, idempotency_key)
        with self._lock:
            existing = self._records.get(key)
            if existing is None or existing.attempt_id != attempt_id:
                raise TaskError("task_reservation_not_held")
            self._records[key] = TaskReservation(
                attempt_id,
                task_name,
                idempotency_key,
                "abandoned",
                now,
                None,
                existing.attempts,
            )

    def reservation(self, task_name: str, idempotency_key: str) -> TaskReservation | None:
        with self._lock:
            found = self._records.get((task_name, idempotency_key))
            return found


@dataclass(frozen=True, slots=True)
class TaskDeadLetter:
    record_id: str
    task_name: str
    idempotency_key: str
    reason: str
    attempts: int


class InMemoryTaskDeadLetters:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: list[TaskDeadLetter] = []

    def record(self, entry: TaskDeadLetter) -> None:
        with self._lock:
            self._entries.append(entry)

    def entries(self) -> tuple[TaskDeadLetter, ...]:
        with self._lock:
            return tuple(self._entries)


@dataclass(frozen=True, slots=True)
class TaskExecution:
    task_name: str
    idempotency_key: str
    status: str  # "completed" | "duplicate" | "busy"
    result: Any
    attempts_used: int
    execution_id: str


TaskBody = Callable[[], Any]


class TaskRunner:
    """Execute a cataloged task body under its idempotency record.

    ``execute`` models a Celery worker: reserve, run with the catalog's
    retry budget, then complete. Redelivery of a completed record is a
    stored-result replay; a reservation from a lost worker is claimable
    after the lease expires, preserving at-least-once execution.
    """

    def __init__(
        self,
        catalog: TaskCatalog,
        idempotency: TaskIdempotencyStore,
        dead_letters: InMemoryTaskDeadLetters,
        *,
        clock: Callable[[], datetime],
        lease_seconds: int = 300,
    ) -> None:
        self._catalog = catalog
        self._idempotency = idempotency
        self._dead_letters = dead_letters
        self._clock = clock
        self._lease_seconds = lease_seconds

    def execute(
        self,
        task_name: str,
        idempotency_key: str,
        body: TaskBody,
        *,
        render_key: Callable[[TaskSpec, str], str] | None = None,
    ) -> TaskExecution:
        spec = self._catalog.spec(task_name)
        key = idempotency_key
        if spec.idempotency == "none":
            key = f"ephemeral:{new_uuid7()}"
        elif render_key is not None:
            key = render_key(spec, key)
        if spec.idempotency != "none" and not idempotency_key:
            raise TaskError("task_idempotency_key_required")
        now = self._clock()
        reservation = self._idempotency.reserve(
            task_name, key, now=now, lease_seconds=self._lease_seconds
        )
        if reservation.status == COMPLETED:
            return TaskExecution(task_name, key, "duplicate", reservation.result, 0, "")
        if not reservation.claimed_now and reservation.status == RESERVED:
            return TaskExecution(task_name, key, "busy", None, 0, reservation.attempt_id)
        attempts = 0
        while True:
            try:
                result = body()
                self._idempotency.complete(
                    task_name, key, reservation.attempt_id, result, now=self._clock()
                )
                return TaskExecution(
                    task_name, key, "completed", result, attempts, reservation.attempt_id
                )
            except Exception as error:  # noqa: BLE001 - dead-letter boundary
                attempts += 1
                if attempts > spec.max_retries:
                    self._idempotency.abandon(
                        task_name, key, reservation.attempt_id, now=self._clock()
                    )
                    if spec.dead_letter:
                        self._dead_letters.record(
                            TaskDeadLetter(
                                new_uuid7(),
                                task_name,
                                key,
                                f"handler_exhausted:{type(error).__name__}:{error}",
                                reservation.attempts + attempts,
                            )
                        )
                        raise TaskError("task_dead_lettered") from error
                    raise TaskError("task_failed") from error

    def crash_before_ack(self, task_name: str, idempotency_key: str, body: TaskBody) -> None:
        """Simulate worker loss after the side effect, before the broker ack.

        The body runs (its side effect lands) but the idempotency record
        stays reserved, which is exactly the state RabbitMQ redelivery
        observes when a worker is killed between execution and ack.
        """
        spec = self._catalog.spec(task_name)
        key = idempotency_key or f"ephemeral:{new_uuid7()}"
        reservation = self._idempotency.reserve(
            task_name, key, now=self._clock(), lease_seconds=self._lease_seconds
        )
        del spec
        body()
        del reservation
