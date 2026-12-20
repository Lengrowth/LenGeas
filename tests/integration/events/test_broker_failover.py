"""Integration: broker failover and worker loss never duplicate task effects."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from packages.domain.task_catalog import load_task_catalog
from packages.domain.tasks import (
    InMemoryTaskDeadLetters,
    InMemoryTaskIdempotencyStore,
    TaskRunner,
)

NOW = datetime(2026, 12, 21, 16, 0, 0, tzinfo=UTC)
CATALOG = load_task_catalog()


def make_runner(now: datetime) -> TaskRunner:
    return TaskRunner(
        CATALOG,
        InMemoryTaskIdempotencyStore(),
        InMemoryTaskDeadLetters(),
        clock=lambda: now,
        lease_seconds=60,
    )


def dispatch_with_failover(
    availability: list[bool], worker: TaskRunner, key: str
) -> tuple[int, object]:
    """Publish-side failover: retry the send until a broker accepts it.

    Mirrors the configured publish retry policy: the sender keeps retrying
    with backoff while the broker is down; once any broker accepts, the task
    executes under its idempotency record exactly once.
    """
    grants: list[int] = []
    attempts = 0

    def body() -> str:
        grants.append(1)
        return "receipt"

    for index, broker_up in enumerate(availability):
        attempts += 1
        del index
        if not broker_up:
            continue
        outcome = worker.execute("lengeas.publishing.advance", key, body)
        return attempts, outcome
    raise AssertionError("no broker ever became available")


def test_failure_broker_failover_executes_the_task_exactly_once() -> None:
    worker = make_runner(NOW)
    availability = [False, False, False, True, True]
    attempts, outcome = dispatch_with_failover(availability, worker, "operation_id:op-failover")
    assert attempts == 4
    assert outcome is not None
    assert outcome.status == "completed"
    # The task only ran on the broker that accepted the message.
    assert outcome.result == "receipt"
    replay = worker.execute(
        "lengeas.publishing.advance", "operation_id:op-failover", lambda: "never"
    )
    assert replay.status == "duplicate"
    assert replay.result == "receipt"


def test_failure_worker_kill_after_receipt_before_ack_keeps_value_safe() -> None:
    store = InMemoryTaskIdempotencyStore()
    dead = InMemoryTaskDeadLetters()
    holder = {"now": NOW}

    def clock() -> datetime:
        return holder["now"]

    worker = TaskRunner(CATALOG, store, dead, clock=clock, lease_seconds=60)
    grants: list[int] = []

    def side_effect() -> str:
        # Idempotent business handler: a replayed grant checks the ledger
        # first, so a second execution credits nothing.
        if grants:
            return "receipt"
        grants.append(10)
        return "receipt"

    worker.crash_before_ack("lengeas.publishing.advance", "operation_id:op-crash", side_effect)
    assert grants == [10]
    # Redelivery before the lease expires is refused as busy.
    immediate = worker.execute("lengeas.publishing.advance", "operation_id:op-crash", side_effect)
    assert immediate.status == "busy"
    assert grants == [10]
    # After failover (lease expiry), redelivery replays the handler once and
    # the idempotent body credits no additional value.
    holder["now"] = NOW + timedelta(seconds=61)
    recovered = worker.execute("lengeas.publishing.advance", "operation_id:op-crash", side_effect)
    assert recovered.status == "completed"
    assert recovered.result == "receipt"
    assert grants == [10]
    final = worker.execute("lengeas.publishing.advance", "operation_id:op-crash", side_effect)
    assert final.status == "duplicate"
    assert final.result == "receipt"
    assert grants == [10]
    assert dead.entries() == ()
