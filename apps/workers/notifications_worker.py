"""Notification dispatch and sweep Celery tasks on the canonical app."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from apps.workers.celery_app import celery_app

_composition: dict[str, Any] = {}


def configure_notifications(
    service: Any,
    *,
    sweeper: Callable[[Any], dict[str, Any]],
) -> None:
    """Wire the notification service and the sweep provider."""
    _composition.update(service=service, sweeper=sweeper)


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.notifications.dispatch",
    queue="email",
    max_retries=6,
    retry_backoff=True,
    retry_backoff_max=3600,
    soft_time_limit=60,
    time_limit=90,
)
def dispatch_notification(self: Any, send_command: dict[str, Any]) -> dict[str, Any]:
    """Execute one send command under its idempotency key."""
    del self
    try:
        service = _composition["service"]
    except KeyError as error:
        raise RuntimeError("notifications_unconfigured") from error
    from packages.domain.notifications.service import SendCommand

    command = SendCommand(
        send_id=str(send_command["send_id"]),
        template_id=str(send_command["template_id"]),
        template_version=int(send_command["template_version"]),
        studio_id=str(send_command["studio_id"]),
        game_id=str(send_command["game_id"]),
        player_id=str(send_command["player_id"]),
        locale=str(send_command.get("locale", "en")),
        variables=dict(send_command.get("variables", {})),
        channels=tuple(send_command["channels"]),
        channel_policy=str(send_command.get("channel_policy", "strict")),
        idempotency_key=str(send_command["idempotency_key"]),
        scheduled_at=send_command.get("scheduled_at"),
        expires_at=send_command.get("expires_at"),
    )
    outcome = service.send(command)
    return {
        "send_id": outcome.send_id,
        "status": outcome.status,
        "channel": outcome.channel,
        "message_id": outcome.message_id,
    }


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.notifications.sweep",
    queue="maintenance",
    max_retries=2,
    retry_backoff=True,
    soft_time_limit=120,
    time_limit=180,
)
def sweep_notifications(self: Any) -> dict[str, Any]:
    """Sweep expired sends and dead-lettered provider deliveries."""
    del self
    try:
        sweeper = _composition["sweeper"]
    except KeyError as error:
        raise RuntimeError("notifications_unconfigured") from error
    result = sweeper(_composition.get("service"))
    if not isinstance(result, dict):
        raise RuntimeError("notification_sweep_result_invalid")
    return dict(result)
