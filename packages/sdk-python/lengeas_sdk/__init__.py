"""LenGeas Python SDK. Typed REST client for the Phase 07 platform contracts."""

from __future__ import annotations

from .client import HttpxTransport, LenGeasClient, Transport
from .errors import ApiError, error_entry
from .events import EventEnvelope
from .idempotency import new_idempotency_key
from .journal import JournalEntry, OfflineJournal
from .retry import RetryDecision, classify_retry, retry_delay_ms
from .tokens import StaticTokenProvider, TokenProvider
from .websocket import WebSocketFrame, decode_frame, encode_frame

__all__ = [
    "ApiError",
    "EventEnvelope",
    "HttpxTransport",
    "JournalEntry",
    "LenGeasClient",
    "OfflineJournal",
    "RetryDecision",
    "StaticTokenProvider",
    "TokenProvider",
    "Transport",
    "WebSocketFrame",
    "classify_retry",
    "decode_frame",
    "encode_frame",
    "error_entry",
    "new_idempotency_key",
    "retry_delay_ms",
]
