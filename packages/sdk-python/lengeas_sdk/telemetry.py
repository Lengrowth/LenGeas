"""Telemetry hooks injected by the host application."""

from __future__ import annotations

from typing import Protocol


class TelemetryHooks(Protocol):
    """Optional observability callbacks; the SDK never requires them."""

    def on_request(self, method: str, path: str) -> None: ...

    def on_response(self, method: str, path: str, status: int, elapsed_ms: int) -> None: ...

    def on_retry(self, attempt: int, delay_ms: int, reason: str) -> None: ...

    def on_error(self, code: str, message: str) -> None: ...


class NoTelemetry:
    """Default no-op hooks."""

    def on_request(self, method: str, path: str) -> None:
        return None

    def on_response(self, method: str, path: str, status: int, elapsed_ms: int) -> None:
        return None

    def on_retry(self, attempt: int, delay_ms: int, reason: str) -> None:
        return None

    def on_error(self, code: str, message: str) -> None:
        return None


class InMemoryTelemetry:
    """Collects hook calls for tests and conformance verification."""

    def __init__(self) -> None:
        self.request_events: list[tuple[str, str]] = []
        self.response_events: list[tuple[str, str, int, int]] = []
        self.retry_events: list[tuple[int, int, str]] = []
        self.error_events: list[tuple[str, str]] = []

    def on_request(self, method: str, path: str) -> None:
        self.request_events.append((method, path))

    def on_response(self, method: str, path: str, status: int, elapsed_ms: int) -> None:
        self.response_events.append((method, path, status, elapsed_ms))

    def on_retry(self, attempt: int, delay_ms: int, reason: str) -> None:
        self.retry_events.append((attempt, delay_ms, reason))

    def on_error(self, code: str, message: str) -> None:
        self.error_events.append((code, message))
