"""Phase 10 Celery deployment, task catalog, and idempotency tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.workers.celery_app import QUEUE_NAMES, celery_app
from apps.workers.monitoring import TaskEventMetrics
from apps.workers.outbox_publisher import replay_outbox, stall_report
from packages.domain.task_catalog import TaskCatalogError, load_task_catalog
from packages.domain.tasks import (
    InMemoryTaskDeadLetters,
    InMemoryTaskIdempotencyStore,
    TaskError,
    TaskRunner,
)

NOW = datetime(2026, 12, 21, 15, 0, 0, tzinfo=UTC)
CATALOG = load_task_catalog()


def runner(
    *, clock_value: datetime = NOW
) -> tuple[TaskRunner, InMemoryTaskIdempotencyStore, InMemoryTaskDeadLetters]:
    store = InMemoryTaskIdempotencyStore()
    dead = InMemoryTaskDeadLetters()
    holder = {"now": clock_value}

    def clock() -> datetime:
        return holder["now"]

    return TaskRunner(CATALOG, store, dead, clock=clock, lease_seconds=60), store, dead


def test_positive_task_catalog_declares_queues_policies_and_digest() -> None:
    assert CATALOG.queues == ("critical", "default", "simulation", "email", "maintenance")
    assert CATALOG.digest == load_task_catalog().digest
    advance = CATALOG.spec("lengeas.publishing.advance")
    assert advance.queue == "critical"
    assert advance.idempotency_key == "operation_id:{operation_id}"
    assert advance.max_retries == 5
    assert advance.soft_time_limit_s < advance.time_limit_s
    fire = CATALOG.spec("lengeas.timers.fire")
    assert fire.idempotency_key == "timer:{timer_id}:{scheduled_due_at}"
    assert fire.queue == "critical"
    dispatch = CATALOG.spec("lengeas.notifications.dispatch")
    assert dispatch.queue == "email"
    assert CATALOG.spec("lengeas.analytics.ingest_batch").queue == "default"


def test_positive_celery_app_declares_quorum_queues_and_confirms() -> None:
    assert QUEUE_NAMES == ("critical", "default", "simulation", "email", "maintenance")
    queues = {queue.name: queue for queue in celery_app.conf.task_queues}
    assert set(queues) == set(QUEUE_NAMES)
    for name, queue in queues.items():
        assert queue.queue_arguments["x-queue-type"] == "quorum", name
        assert queue.queue_arguments["x-dead-letter-exchange"] == "lengeas.dlx"
        assert queue.durable is True
    assert celery_app.conf.task_create_missing_queues is False
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.broker_transport_options["confirm_timeout"] == 5.0
    assert celery_app.conf.result_expires == 3600
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert celery_app.conf.worker_send_task_events is True


def test_positive_celery_routes_and_beat_match_the_task_catalog() -> None:
    routes = celery_app.conf.task_routes
    for spec in CATALOG.specs.values():
        assert routes.get(spec.name, {}).get("queue") == spec.queue, spec.name
    beat = celery_app.conf.beat_schedule
    assert beat["outbox-replay"]["task"] == "lengeas.outbox.replay"
    assert beat["outbox-replay"]["options"]["queue"] == "critical"
    assert beat["outbox-stall-report"]["task"] == "lengeas.outbox.stall_report"
    assert beat["outbox-stall-report"]["options"]["queue"] == "maintenance"
    assert replay_outbox.name == "lengeas.outbox.replay"
    assert stall_report.name == "lengeas.outbox.stall_report"


def test_positive_catalog_rejects_invalid_entries() -> None:
    import copy
    import tempfile
    from pathlib import Path

    document = {
        "queues": {name: {"description": "x", "worker_concurrency": 1} for name in CATALOG.queues},
        "broker_policy": dict(CATALOG.broker_policy),
        "tasks": [
            {
                "name": "lengeas.test.wrong_queue",
                "queue": "urgent",
                "idempotency": "none",
                "idempotency_key": None,
                "max_retries": 1,
                "backoff_s": 1,
                "backoff_max_s": 2,
                "soft_time_limit_s": 10,
                "time_limit_s": 20,
                "dead_letter": True,
                "owner": "x",
                "runbook": "docs/runbooks/queue-backlog.md",
            }
        ],
    }
    import yaml

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "catalog.yaml"
        path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
        with pytest.raises(TaskCatalogError, match="task_queue_invalid"):
            load_task_catalog(path)
        fixed = copy.deepcopy(document)
        fixed["tasks"][0]["queue"] = "critical"
        fixed["tasks"][0]["idempotency"] = "task"
        path.write_text(yaml.safe_dump(fixed, sort_keys=False), encoding="utf-8")
        with pytest.raises(TaskCatalogError, match="task_idempotency_key_required"):
            load_task_catalog(path)
        fixed["tasks"][0]["idempotency_key"] = "k:{id}"
        fixed["tasks"][0]["time_limit_s"] = 5
        path.write_text(yaml.safe_dump(fixed, sort_keys=False), encoding="utf-8")
        with pytest.raises(TaskCatalogError, match="task_time_limit_invalid"):
            load_task_catalog(path)


def test_positive_task_runner_executes_once_and_replays_stored_results() -> None:
    worker, store, dead = runner()
    calls: list[str] = []

    def body() -> dict[str, int]:
        calls.append("run")
        return {"granted": 10}

    first = worker.execute("lengeas.publishing.advance", "operation_id:op-1", body)
    assert first.status == "completed"
    assert first.result == {"granted": 10}
    duplicate = worker.execute("lengeas.publishing.advance", "operation_id:op-1", body)
    assert duplicate.status == "duplicate"
    assert duplicate.result == {"granted": 10}
    assert calls == ["run"]
    assert dead.entries() == ()
    assert (
        store.reservation("lengeas.publishing.advance", "operation_id:op-1").status == "completed"
    )


def test_positive_task_runner_requires_idempotency_keys_for_scoped_tasks() -> None:
    worker, _, _ = runner()
    with pytest.raises(TaskError, match="task_idempotency_key_required"):
        worker.execute("lengeas.publishing.advance", "", lambda: None)


def test_negative_unregistered_tasks_fail_closed() -> None:
    worker, _, _ = runner()
    with pytest.raises(TaskCatalogError, match="task_not_registered"):
        worker.execute("lengeas.unknown.task", "k", lambda: None)


def test_failure_exhausted_retries_dead_letter_and_abandon() -> None:
    worker, store, dead = runner()

    def failing() -> None:
        raise RuntimeError("provider down")

    spec = CATALOG.spec("lengeas.notifications.dispatch")
    with pytest.raises(TaskError, match="task_dead_lettered"):
        worker.execute("lengeas.notifications.dispatch", "notification:send-1", failing)
    entries = dead.entries()
    assert len(entries) == 1
    assert entries[0].reason.startswith("handler_exhausted:RuntimeError")
    assert store.reservation("lengeas.notifications.dispatch", "notification:send-1").status == (
        "abandoned"
    )
    # A later redelivery retries fresh work, not the abandoned result.
    attempts = [0]

    def recovers() -> str:
        attempts[0] += 1
        if attempts[0] == 1:
            raise RuntimeError("still down")
        return "delivered"

    second = worker.execute("lengeas.notifications.dispatch", "notification:send-1", recovers)
    assert second.status == "completed"
    assert second.attempts_used == 1
    del spec


def test_failure_worker_loss_after_side_effect_redelivers_safely() -> None:
    """The phase-required failure: kill the worker after the external
    receipt but before the broker acknowledgment."""
    worker, store, _ = runner()
    grants: list[int] = []

    def side_effect() -> str:
        grants.append(10)
        return "receipt-1"

    worker.crash_before_ack("lengeas.publishing.advance", "operation_id:op-9", side_effect)
    assert grants == [10]
    reservation = store.reservation("lengeas.publishing.advance", "operation_id:op-9")
    assert reservation is not None
    assert reservation.status == "reserved"
    assert reservation.attempts == 0

    # Immediate redelivery while the lost worker's lease is live reports busy.
    immediate = worker.execute("lengeas.publishing.advance", "operation_id:op-9", side_effect)
    assert immediate.status == "busy"
    assert grants == [10]

    # After the lease expires the redelivery claims the record and reruns the
    # (idempotent) body; the business grant happens only once because the
    # handler itself is idempotent, matching the charter's integrity metric.
    expired = TaskRunner(
        CATALOG,
        store,
        InMemoryTaskDeadLetters(),
        clock=lambda: NOW + timedelta(seconds=61),
        lease_seconds=60,
    )
    redelivered = expired.execute("lengeas.publishing.advance", "operation_id:op-9", side_effect)
    assert redelivered.status == "completed"
    assert redelivered.result == "receipt-1"
    assert len(grants) == 2  # at-least-once execution
    replay = expired.execute("lengeas.publishing.advance", "operation_id:op-9", side_effect)
    assert replay.status == "duplicate"
    assert replay.result == "receipt-1"
    assert len(grants) == 2


def test_failure_flaky_body_recovers_within_retry_budget() -> None:
    worker, _, dead = runner()
    attempts = [0]

    def flaky() -> str:
        attempts[0] += 1
        if attempts[0] < 2:
            raise RuntimeError("transient")
        return "ok"

    outcome = worker.execute(
        "lengeas.reconciliation.run", "reconciliation:studio-1:2026-12-21", flaky
    )
    assert outcome.status == "completed"
    assert outcome.attempts_used == 1
    assert dead.entries() == ()


def test_security_task_names_and_queues_are_allowlisted() -> None:
    for spec in CATALOG.specs.values():
        assert spec.name.startswith("lengeas.")
        assert spec.queue in QUEUE_NAMES
        assert spec.runbook.startswith("docs/runbooks/")


def test_security_outbox_tasks_fail_closed_without_composition() -> None:
    with pytest.raises(RuntimeError, match="outbox_publication_unconfigured"):
        replay_outbox.run()
    with pytest.raises(RuntimeError, match="outbox_publication_unconfigured"):
        stall_report.run()


def test_positive_monitoring_collects_task_events_into_queue_metrics() -> None:
    metrics = TaskEventMetrics()
    metrics.observe(
        {
            "type": "task-sent",
            "uuid": "t-1",
            "name": "lengeas.timers.fire",
            "queue": "critical",
            "timestamp": 100.0,
        }
    )
    metrics.observe({"type": "task-received", "uuid": "t-1", "timestamp": 100.5})
    metrics.observe(
        {
            "type": "task-sent",
            "uuid": "t-2",
            "name": "lengeas.notifications.dispatch",
            "queue": "email",
            "timestamp": 101.0,
        }
    )
    assert metrics.queue_depth() == 2
    assert metrics.depth_by_queue() == {"critical": 1, "email": 1}
    assert metrics.oldest_queued_age_seconds(103.0) == 3.0
    metrics.observe({"type": "task-started", "uuid": "t-1", "timestamp": 102.0})
    metrics.observe({"type": "task-succeeded", "uuid": "t-1", "timestamp": 103.0})
    assert metrics.queue_depth(queue="critical") == 0
    assert metrics.queue_depth(queue="email") == 1
    snapshot = metrics.snapshot(104.0)
    assert snapshot["in_flight"] == 1
    assert snapshot["completed"] == 1
    metrics.observe({"type": "task-failed", "uuid": "t-2", "timestamp": 105.0})
    assert metrics.snapshot(106.0)["failed"] == 1
