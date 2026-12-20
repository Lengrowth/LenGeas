"""Notification send, inbox, claim, and preference routes (Phase 10)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import time as dt_time
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.domain.notifications.service import (
    NotificationError,
    PlayerPreferences,
    SendCommand,
)

TrustedIdentity = Callable[[], Awaitable[tuple[Any, Any]]]

NOT_FOUND_CODES = frozenset({"inbox_message_not_found"})


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SendBody(StrictModel):
    template_id: str = Field(min_length=1, max_length=128)
    template_version: int = Field(ge=1)
    locale: str = Field(default="en", min_length=2, max_length=16)
    variables: dict[str, Any] = Field(default_factory=dict)
    channels: list[str] = Field(min_length=1)
    channel_policy: str = Field(default="strict", pattern="^(strict|failover)$")
    scheduled_at: str | None = None
    expires_at: str | None = None


class PreferencesBody(StrictModel):
    channel_opt_out: list[str] = Field(default_factory=list)
    quiet_start: str | None = None
    quiet_end: str | None = None
    marketing_consent: bool = False
    timezone_offset_minutes: int = Field(default=0, ge=-720, le=840)


def _status(code: str) -> int:
    if code in NOT_FOUND_CODES:
        return 404
    return 422


def _iso(value: str | None) -> Any:
    if value is None:
        return None
    from datetime import datetime

    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def create_notifications_router(
    service: Any,
    preference_store: Any,
    trusted_identity: TrustedIdentity,
    *,
    claim_handler: Callable[[Any, str], Any] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/games/{game_id}")

    async def identity() -> tuple[Any, Any]:
        try:
            return await trusted_identity()
        except Exception as error:
            raise HTTPException(401, detail={"code": "authentication_required"}) from error

    @router.post("/players/{player_id}/notifications/send", status_code=201)
    async def send_notification(
        game_id: str,
        player_id: str,
        body: SendBody,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        principal = who[0]
        try:
            command = SendCommand(
                send_id=idempotency_key,
                template_id=body.template_id,
                template_version=body.template_version,
                studio_id=str(getattr(principal, "studio_id", "studio-1")),
                game_id=game_id,
                player_id=player_id,
                locale=body.locale,
                variables=body.variables,
                channels=tuple(body.channels),
                channel_policy=body.channel_policy,
                idempotency_key=idempotency_key,
                scheduled_at=_iso(body.scheduled_at),
                expires_at=_iso(body.expires_at),
            )
            outcome = service.send(command)
        except NotificationError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {
            "send_id": outcome.send_id,
            "status": outcome.status,
            "channel": outcome.channel,
            "message_id": outcome.message_id,
        }

    @router.get("/players/{player_id}/notifications/inbox")
    async def list_inbox(
        game_id: str,
        player_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        del who, game_id
        messages = service.inbox.messages(player_id)
        return {
            "messages": [
                {
                    "message_id": message.message_id,
                    "title": message.title,
                    "body": message.body,
                    "reward_action_id": message.reward_action_id,
                    "created_at": message.created_at.isoformat().replace("+00:00", "Z"),
                    "read": message.read_at is not None,
                    "claimed": message.claimed_at is not None,
                }
                for message in messages
            ]
        }

    @router.post("/players/{player_id}/notifications/inbox/{message_id}/claim")
    async def claim_reward(
        game_id: str,
        player_id: str,
        message_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        del who, game_id
        handler = claim_handler or (lambda message, action_id: None)
        try:
            claimed = service.claim_reward(
                message_id,
                player_id,
                claim_handler=lambda message: handler(message, str(message.reward_action_id)),
            )
        except NotificationError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {
            "message_id": claimed.message_id,
            "claimed": claimed.claimed_at is not None,
            "reward_action_id": claimed.reward_action_id,
        }

    @router.put("/players/{player_id}/notifications/preferences")
    async def save_preferences(
        game_id: str,
        player_id: str,
        body: PreferencesBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        del who, game_id
        preferences = PlayerPreferences(
            player_id,
            frozenset(body.channel_opt_out),
            dt_time.fromisoformat(body.quiet_start) if body.quiet_start else None,
            dt_time.fromisoformat(body.quiet_end) if body.quiet_end else None,
            body.marketing_consent,
            body.timezone_offset_minutes,
        )
        preference_store.save(preferences)
        return {"player_id": player_id, "channel_opt_out": sorted(body.channel_opt_out)}

    return router
