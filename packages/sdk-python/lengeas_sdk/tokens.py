"""Supabase token provider interface. The SDK never stores credentials."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Protocol


class TokenProvider(Protocol):
    """Returns the current bearer credential for the Supabase-signed player session.

    Implementations refresh on demand; the SDK calls the provider before every
    request and again after an authentication challenge, and never logs or
    persists the returned value.
    """

    def token(self) -> Awaitable[str]: ...  # pragma: no cover - protocol shape


class StaticTokenProvider:
    """Deterministic provider used by tests and local tooling."""

    def __init__(self, value: str) -> None:
        if not value:
            raise ValueError("token_value_required")
        self._value = value

    async def token(self) -> str:
        return self._value
