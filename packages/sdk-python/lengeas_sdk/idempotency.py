"""Idempotency key helpers for value-changing commands."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from .ids import new_uuid7


def new_idempotency_key() -> str:
    """Return a fresh UUIDv7 idempotency key."""
    return new_uuid7()


def command_fingerprint(action_id: str, payload: Mapping[str, Any]) -> str:
    """Stable SHA-256 fingerprint of an action payload for replay comparison."""
    canonical = json.dumps(
        {"action_id": action_id, "payload": dict(payload)},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
