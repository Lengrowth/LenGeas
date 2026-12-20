"""Per-environment pseudonymous analytics identifiers."""

from __future__ import annotations

import hashlib
import hmac

PSEUDONYM_SECRET_NAME = "ANALYTICS_PSEUDONYM_SECRET"


def pseudonym_player_id(environment: str, player_id: str, secret: bytes) -> str:
    """Stable per-environment pseudonym; never reversible without the secret.

    Different environments derive different pseudonyms for the same player,
    so lake data can never be joined across environments.
    """
    if not environment or not player_id:
        raise ValueError("pseudonym_scope_required")
    if not secret:
        raise ValueError("pseudonym_secret_required")
    message = f"{environment}:{player_id}".encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()
