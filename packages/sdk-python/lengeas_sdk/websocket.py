"""WebSocket protocol base: typed frame encoding and decoding."""

from __future__ import annotations

import json
from typing import Any

from .catalog import WEBSOCKET_FRAMES


class WebSocketProtocolError(ValueError):
    """A WebSocket frame violated the documented protocol contract."""


class WebSocketFrame:
    """One typed protocol frame; transport wiring stays platform-specific."""

    __slots__ = ("frame", "body")

    def __init__(self, frame: str, body: dict[str, Any]) -> None:
        definition = WEBSOCKET_FRAMES.get(frame)
        if definition is None:
            raise WebSocketProtocolError("unknown_websocket_frame")
        if set(body) != set(definition[1]):
            raise WebSocketProtocolError("frame_fields_invalid")
        self.frame = frame
        self.body = dict(body)

    def direction(self) -> str:
        return WEBSOCKET_FRAMES[self.frame][0]

    def encode(self) -> str:
        return json.dumps({"frame": self.frame, **self.body}, sort_keys=True, separators=(",", ":"))


def encode_frame(frame: str, body: dict[str, Any]) -> str:
    return WebSocketFrame(frame, body).encode()


def decode_frame(text: str) -> WebSocketFrame:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise WebSocketProtocolError("frame_not_json") from error
    if not isinstance(payload, dict) or "frame" not in payload:
        raise WebSocketProtocolError("frame_invalid")
    frame = str(payload.pop("frame"))
    return WebSocketFrame(frame, {key: value for key, value in payload.items()})
