"""Outbox publisher Celery tasks on the canonical app.

The deployment composition wires the durable store and the broker
adapter through :func:`configure_outbox_publication`; unwired, the
tasks fail closed exactly like the rest of the platform composition
(partial configuration never serves traffic).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from apps.workers.celery_app import celery_app
from packages.domain.outbox import OutboxPublisher, OutboxStallDetector

_composition: dict[str, Any] = {}


def configure_outbox_publication(
    store: Any,
    broker: Any,
    *,
    clock: Callable[[], Any],
    policy: Any | None = None,
    stall_seconds: int = 300,
) -> None:
    """Wire the durable outbox store and broker adapter (deployment step)."""
    _composition.update(
        store=store,
        broker=broker,
        clock=clock,
        policy=policy,
        stall_seconds=stall_seconds,
    )


def _require(key: str) -> Any:
    try:
        return _composition[key]
    except KeyError as error:
        raise RuntimeError("outbox_publication_unconfigured") from error


def _publisher() -> OutboxPublisher:
    return OutboxPublisher(
        _require("store"),
        _require("broker"),
        clock=_require("clock"),
        policy=_require("policy") if _composition.get("policy") else None,
    )


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.outbox.replay",
    queue="critical",
    max_retries=0,
    soft_time_limit=240,
    time_limit=300,
)
def replay_outbox(self: Any) -> dict[str, Any]:
    """Drain the pending outbox once; the beat schedule re-issues this task."""
    del self
    outcome = _publisher().replay_backlog()
    return {
        "published": outcome.published,
        "duplicates": outcome.duplicates,
        "released": outcome.released,
        "failed": outcome.failed,
        "dead_lettered": outcome.dead_lettered,
        "pending": outcome.pending,
        "oldest_pending_age_seconds": outcome.oldest_pending_age_seconds,
    }


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.outbox.stall_report",
    queue="maintenance",
    max_retries=2,
    retry_backoff=True,
    retry_backoff_max=300,
    soft_time_limit=60,
    time_limit=90,
)
def stall_report(self: Any) -> dict[str, Any]:
    """Daily stall detection over the durable outbox."""
    del self
    detector = OutboxStallDetector(
        _require("store"),
        clock=_require("clock"),
        stall_seconds=int(_composition.get("stall_seconds", 300)),
    )
    return detector.report()
