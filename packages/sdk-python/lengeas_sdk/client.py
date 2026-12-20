"""Typed REST client with retries, idempotency, ETags, cursors, and polling."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol

import httpx

from . import catalog as catalog_module
from .cursors import Cursor, page_items
from .errors import ApiError, parse_error_body
from .retry import classify_retry
from .telemetry import InMemoryTelemetry, NoTelemetry
from .tokens import TokenProvider

CATALOG = catalog_module


class Transport(Protocol):
    """One HTTP round trip; implementations must not retry internally."""

    async def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: str | None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]: ...


class HttpxTransport:
    """Production transport over httpx with bearer authentication."""

    def __init__(self, base_url: str) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url_invalid")
        self.base_url = base_url.rstrip("/")

    async def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: str | None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        async with httpx.AsyncClient() as client:
            response = await client.request(
                method,
                f"{self.base_url}{url}",
                headers=headers,
                content=body.encode() if body is not None else None,
            )
        response_headers = {key.lower(): value for key, value in response.headers.items()}
        try:
            payload: dict[str, Any] = response.json()
        except (json.JSONDecodeError, ValueError):
            payload = {}
        return response.status_code, response_headers, payload


class LenGeasClient:
    """The LenGeas platform REST client.

    The client sends intent and receives authoritative state; it never sends a
    resulting balance, reward, entitlement, or progression status. Additive
    unknown response fields are tolerated and preserved in returned mappings.
    """

    def __init__(
        self,
        transport: Transport,
        token_provider: TokenProvider,
        *,
        sdk_version: str = "0.1.0",
        telemetry: Any | None = None,
        delayer: Callable[[int], Awaitable[None]] | None = None,
        major_version_required: int | None = None,
    ) -> None:
        self.transport = transport
        self.token_provider = token_provider
        self.sdk_version = sdk_version
        self.telemetry = telemetry or NoTelemetry()
        self._delayer = delayer or self._default_delayer
        self._negotiated = False
        self.major_version_required = (
            major_version_required
            if major_version_required is not None
            else CATALOG.COMPATIBILITY.major
        )

    @staticmethod
    async def _default_delayer(delay_ms: int) -> None:
        await asyncio.sleep(delay_ms / 1000)

    async def _request_once(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        request_headers = {
            CATALOG.AUTH_HEADER: f"{CATALOG.AUTH_SCHEME} {await self.token_provider.token()}",
            CATALOG.SDK_VERSION_HEADER: self.sdk_version,
            CATALOG.VERSION_HEADER: CATALOG.API_VERSION,
        }
        if headers:
            request_headers.update(headers)
        encoded = (
            json.dumps(dict(body), sort_keys=True, separators=(",", ":"))
            if body is not None
            else None
        )
        self.telemetry.on_request(method, path)
        started = time.perf_counter()
        status, response_headers, payload = await self.transport.request(
            method, path, request_headers, encoded
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        self.telemetry.on_response(method, path, status, elapsed_ms)
        return status, response_headers, payload

    async def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        await self._ensure_negotiated()
        attempt = 1
        while True:
            status, response_headers, payload = await self._request_once(
                method, path, headers=headers, body=body
            )
            if status < 400:
                return status, response_headers, payload
            code = str(
                (payload.get("error") or {}).get("code", "") if isinstance(payload, dict) else ""
            )
            if status == 401 and attempt == 1:
                attempt += 1
                continue
            retry_after_ms: int | None = None
            retry_after = response_headers.get(CATALOG.RETRY_AFTER_HEADER.lower(), "")
            if retry_after.isdigit():
                retry_after_ms = int(retry_after) * 1000
            decision = classify_retry(
                attempt=attempt,
                http_status=status,
                code=code,
                retry_after_ms=retry_after_ms,
            )
            if not decision.retryable:
                error = parse_error_body(
                    payload if isinstance(payload, dict) else {}, fallback_status=status
                )
                self.telemetry.on_error(error.code, error.message)
                raise error
            self.telemetry.on_retry(decision.attempt, decision.delay_ms, decision.reason)
            await self._delayer(decision.delay_ms)
            attempt += 1

    async def _ensure_negotiated(self) -> None:
        if self._negotiated:
            return
        status, _, payload = await self._request_once("GET", f"{CATALOG.BASE_PATH}/version")
        if status != 200 or not isinstance(payload, dict):
            raise ApiError(
                "version_not_supported",
                "The server did not return a version document.",
                http_status=status,
                retryable=False,
            )
        server_version = str(payload.get("api_version", ""))
        major = int(server_version.split(".")[0]) if server_version else -1
        if major != self.major_version_required:
            raise ApiError(
                "version_not_supported",
                f"Server major version {major} is not supported by this SDK.",
                http_status=status,
                retryable=False,
            )
        self._negotiated = True

    async def negotiate_version(self) -> dict[str, Any]:
        """Explicitly run version negotiation and return the version document."""
        if self._negotiated:
            return {"api_version": CATALOG.API_VERSION}
        status, _, payload = await self._request_once("GET", f"{CATALOG.BASE_PATH}/version")
        if status != 200 or not isinstance(payload, dict):
            raise ApiError(
                "version_not_supported",
                "The server did not return a version document.",
                http_status=status,
                retryable=False,
            )
        self._validate_server_version(payload, status)
        self._negotiated = True
        return payload

    def _validate_server_version(self, payload: dict[str, Any], status: int) -> None:
        server_version = str(payload.get("api_version", ""))
        major = int(server_version.split(".")[0]) if server_version else -1
        if major != self.major_version_required:
            raise ApiError(
                "version_not_supported",
                f"Server major version {major} is not supported by this SDK.",
                http_status=status,
                retryable=False,
            )

    async def read_state(
        self, game_id: str, player_id: str, *, if_match: str | None = None
    ) -> tuple[dict[str, Any], str]:
        """Read authoritative state; returns (body, etag)."""
        headers = {CATALOG.IF_MATCH_HEADER: if_match} if if_match else {}
        template = CATALOG.PATHS["read_state"][1]
        path = template.format(game_id=game_id, player_id=player_id)
        status, response_headers, payload = await self._request("GET", path, headers=headers)
        if status != 200 or not isinstance(payload, dict):
            raise ApiError(
                "unknown_error",
                "The state document was malformed.",
                http_status=status,
                retryable=False,
            )
        return payload, response_headers.get(CATALOG.ETAG_HEADER.lower(), "")

    async def execute_action(
        self,
        game_id: str,
        player_id: str,
        action_id: str,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str,
        expected_state_version: int = 0,
        game_profile_id: str = "",
    ) -> dict[str, Any]:
        """Execute a named action; the idempotency key is mandatory."""
        if not idempotency_key:
            raise ValueError("idempotency_key_required")
        template = CATALOG.PATHS["execute_action"][1]
        path = template.format(game_id=game_id, player_id=player_id, action_id=action_id)
        body = {
            "payload": dict(payload),
            "expected_state_version": expected_state_version,
            "game_profile_id": game_profile_id,
        }
        status, _, response = await self._request(
            "POST",
            path,
            headers={CATALOG.IDEMPOTENCY_HEADER: idempotency_key},
            body=body,
        )
        if not isinstance(response, dict):
            raise ApiError(
                "unknown_error",
                "The action receipt was malformed.",
                http_status=status,
                retryable=False,
            )
        return response

    async def read_receipt(self, game_id: str, player_id: str, receipt_id: str) -> dict[str, Any]:
        template = CATALOG.PATHS["read_receipt"][1]
        path = template.format(game_id=game_id, player_id=player_id, receipt_id=receipt_id)
        status, _, payload = await self._request("GET", path)
        if status != 200 or not isinstance(payload, dict):
            raise ApiError(
                "unknown_error",
                "The receipt document was malformed.",
                http_status=status,
                retryable=False,
            )
        return payload

    async def list_progression(self, game_id: str, player_id: str, graph_id: str) -> dict[str, Any]:
        template = CATALOG.PATHS["list_progression"][1]
        path = f"{template.format(game_id=game_id, player_id=player_id)}?graph_id={graph_id}"
        status, _, payload = await self._request("GET", path)
        if not isinstance(payload, dict):
            raise ApiError(
                "unknown_error", "Malformed projection.", http_status=status, retryable=False
            )
        return payload

    async def list_quests(self, game_id: str, player_id: str) -> dict[str, Any]:
        template = CATALOG.PATHS["list_quests"][1]
        path = f"{template.format(game_id=game_id, player_id=player_id)}?game_profile_id=profile"
        status, _, payload = await self._request("GET", path)
        if not isinstance(payload, dict):
            raise ApiError(
                "unknown_error", "Malformed projection.", http_status=status, retryable=False
            )
        return payload

    async def list_achievements(self, game_id: str, player_id: str) -> dict[str, Any]:
        template = CATALOG.PATHS["list_achievements"][1]
        path = f"{template.format(game_id=game_id, player_id=player_id)}?game_profile_id=profile"
        status, _, payload = await self._request("GET", path)
        if not isinstance(payload, dict):
            raise ApiError(
                "unknown_error", "Malformed projection.", http_status=status, retryable=False
            )
        return payload

    async def poll_operation(
        self,
        game_id: str,
        player_id: str,
        operation_id: str,
        *,
        max_polls: int = 10,
    ) -> dict[str, Any]:
        """Poll an operation resource until a terminal status."""
        template = CATALOG.PATHS["read_operation"][1]
        path = template.format(game_id=game_id, player_id=player_id, operation_id=operation_id)
        terminal = set(CATALOG.OPERATION_STATUSES) - {"queued", "running"}
        for _ in range(max_polls):
            status, _, payload = await self._request("GET", path)
            if status == 200 and isinstance(payload, dict):
                if str(payload.get("status", "")) in terminal:
                    return payload
            await self._delayer(1)
        raise ApiError(
            "operation_polling_timeout",
            "The operation did not reach a terminal status.",
            http_status=status,
            retryable=False,
        )

    async def list_all_items(self, game_id: str, player_id: str) -> list[dict[str, Any]]:
        """Follow opaque cursors until the collection is exhausted."""
        template = CATALOG.PATHS["list_items"][1]
        path = template.format(game_id=game_id, player_id=player_id)
        collected: list[dict[str, Any]] = []
        cursor: Cursor | None = None
        while True:
            query = f"{path}?{CATALOG.CURSOR_PARAMETER}={cursor.as_query()}" if cursor else path
            status, _, payload = await self._request("GET", query)
            if status != 200 or not isinstance(payload, dict):
                raise ApiError(
                    "unknown_error", "Malformed page.", http_status=status, retryable=False
                )
            items, cursor = page_items(payload)
            collected.extend(items)
            if cursor is None:
                return collected


__all__ = [
    "HttpxTransport",
    "InMemoryTelemetry",
    "LenGeasClient",
    "Transport",
]
