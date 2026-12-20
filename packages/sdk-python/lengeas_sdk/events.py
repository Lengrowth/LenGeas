"""Typed domain event envelopes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .catalog import EVENT_TYPES


class EventError(ValueError):
    """An event envelope violated the documented contract."""


class EventEnvelope:
    """One domain fact in past tense with identity and causation metadata."""

    __slots__ = (
        "event_id",
        "event_type",
        "occurred_at",
        "game_id",
        "player_id",
        "subject_id",
        "correlation_id",
        "causation_id",
        "payload",
    )

    def __init__(self, body: dict[str, Any]) -> None:
        event_id = str(body.get("event_id", ""))
        event_type = str(body.get("type", ""))
        if not event_id or not event_type:
            raise EventError("event_envelope_invalid")
        occurred = body.get("occurred_at")
        occurred_at = (
            occurred
            if isinstance(occurred, datetime)
            else datetime.fromisoformat(str(occurred).replace("Z", "+00:00"))
        )
        self.event_id = event_id
        self.event_type = event_type
        self.occurred_at = occurred_at if occurred_at.tzinfo else occurred_at.replace(tzinfo=UTC)
        self.game_id = str(body.get("game_id", ""))
        self.player_id = str(body.get("player_id", ""))
        self.subject_id = str(body.get("subject_id", ""))
        self.correlation_id = str(body.get("correlation_id", ""))
        self.causation_id = str(body.get("causation_id", ""))
        self.payload = body.get("payload", {})

    @property
    def known_type(self) -> bool:
        return self.event_type in set(EVENT_TYPES)

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "type": self.event_type,
            "occurred_at": self.occurred_at.isoformat().replace("+00:00", "Z"),
            "game_id": self.game_id,
            "player_id": self.player_id,
            "subject_id": self.subject_id,
            "correlation_id": self.correlation_id,
            "causation_id": self.causation_id,
            "payload": dict(self.payload) if isinstance(self.payload, dict) else {},
        }
