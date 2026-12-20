"""Celery workflow that advances resumable publishing operations."""

from __future__ import annotations

import os
from typing import Any

from celery import Celery  # type: ignore[import-untyped]

celery_app = Celery(
    "lengeas_publishing",
    broker=os.environ.get("CELERY_BROKER_URL"),
    backend=os.environ.get("CELERY_RESULT_BACKEND") or None,
)
celery_app.conf.update(
    task_default_queue="critical",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_track_started=True,
)


def _compose() -> Any:
    """Build the publishing composition from configured durable adapters."""
    from datetime import UTC, datetime

    from packages.domain.publishing import InMemoryPublishingService
    from packages.domain.registry import InMemoryDefinitionRegistry, InMemoryModuleRegistry

    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    service = InMemoryPublishingService(
        registry,
        modules,
        soak=_parse_hours(os.environ.get("PUBLISHING_SOAK_HOURS", "24")),
        clock=lambda: datetime.now(UTC),
    )
    return registry, modules, service


def _parse_hours(value: str) -> Any:
    from datetime import timedelta

    hours = float(value)
    return timedelta(hours=hours)


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.publishing.advance",
    queue="critical",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True,
    max_retries=5,
    soft_time_limit=300,
    time_limit=360,
)
def advance_operation(self: Any, operation_id: str, actor_id: str) -> dict[str, Any]:
    """Advance one operation; succeeded content-addressed stages never rerun."""
    del self
    _, _, service = _compose()
    from packages.domain.registry import ActorRef

    operation = service.advance(operation_id, ActorRef(actor_id, "service_account"))
    return {
        "operation_id": operation.operation_id,
        "status": operation.status,
        "failure_code": operation.failure_code,
        "completed_stages": [
            attempt.stage for attempt in operation.stages if attempt.status == "succeeded"
        ],
    }


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.publishing.resume",
    queue="critical",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True,
    max_retries=5,
    soft_time_limit=300,
    time_limit=360,
)
def resume_operation(self: Any, operation_id: str, actor_id: str) -> dict[str, Any]:
    del self
    _, _, service = _compose()
    from packages.domain.registry import ActorRef

    operation = service.resume(operation_id, ActorRef(actor_id, "service_account"))
    return {
        "operation_id": operation.operation_id,
        "status": operation.status,
        "failure_code": operation.failure_code,
    }
