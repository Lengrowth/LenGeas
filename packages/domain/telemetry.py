"""W3C trace context propagation and structured telemetry records."""

from __future__ import annotations

import re
import secrets
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

TRACEPARENT_PATTERN = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
LOG_REQUIRED_FIELDS = (
    "timestamp",
    "environment",
    "service",
    "severity",
    "outcome",
)


class TelemetryError(ValueError):
    """A trace context or telemetry record violated its contract."""


@dataclass(frozen=True, slots=True)
class TraceContext:
    """W3C traceparent context: one span of one trace."""

    trace_id: str
    span_id: str
    flags: str = "01"

    def __post_init__(self) -> None:
        if not TRACEPARENT_PATTERN.fullmatch(self.format()):
            raise TelemetryError("trace_context_invalid")

    @staticmethod
    def parse(traceparent: str) -> TraceContext:
        match = TRACEPARENT_PATTERN.fullmatch(traceparent.strip())
        if match is None:
            raise TelemetryError("trace_context_invalid")
        return TraceContext(match.group(1), match.group(2), match.group(3))

    @classmethod
    def root(cls) -> TraceContext:
        return cls(new_trace_id(), new_span_id())

    def format(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-{self.flags}"

    def child(self) -> TraceContext:
        """The next span of the same trace."""
        return TraceContext(self.trace_id, new_span_id(), self.flags)


def new_trace_id() -> str:
    return secrets.token_hex(16)


def new_span_id() -> str:
    value = secrets.token_hex(8)
    return value if value != "0000000000000000" else new_span_id()


@dataclass(frozen=True, slots=True)
class TraceSpan:
    service: str
    operation: str
    context: TraceContext
    parent_span_id: str | None = None
    attributes: Mapping[str, Any] | None = None


class InMemoryTraceCollector:
    """Thread-safe span collector used to prove end-to-end trace continuity."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._spans: list[TraceSpan] = []

    def record(self, span: TraceSpan) -> None:
        with self._lock:
            self._spans.append(span)

    def spans(self) -> tuple[TraceSpan, ...]:
        with self._lock:
            return tuple(self._spans)

    def trace_ids(self) -> frozenset[str]:
        with self._lock:
            return frozenset(span.context.trace_id for span in self._spans)

    def services_for(self, trace_id: str) -> list[str]:
        with self._lock:
            return [span.service for span in self._spans if span.context.trace_id == trace_id]


def trace_from_envelope(envelope: Mapping[str, Any]) -> TraceContext | None:
    """Carry the producing span's context into a consumer boundary."""
    raw = envelope.get("traceparent")
    if raw in (None, ""):
        return None
    return TraceContext.parse(str(raw))


def inject_trace(
    headers: dict[str, str], context: TraceContext, *, request_id: str | None = None
) -> dict[str, str]:
    updated = dict(headers)
    updated["traceparent"] = context.format()
    if request_id:
        updated["x-request-id"] = request_id
    return updated


def build_log_record(
    *,
    timestamp: str,
    environment: str,
    service: str,
    severity: str,
    outcome: str,
    version: str = "0.10.0",
    region: str = "eu-central-1",
    traceparent: str | None = None,
    request_id: str | None = None,
    studio_id: str | None = None,
    game_id: str | None = None,
    player_id: str | None = None,
    action_id: str | None = None,
    event_id: str | None = None,
    task_id: str | None = None,
    match_id: str | None = None,
    definition_digest: str | None = None,
    duration_ms: int | None = None,
    error_code: str | None = None,
) -> dict[str, Any]:
    """One structured JSON log line per docs/18.

    Required fields are always present; pseudonymous and domain IDs are
    included only when relevant; error codes are stable snake_case and
    stack traces never appear.
    """
    if severity not in {"debug", "info", "warn", "error"}:
        raise TelemetryError("log_severity_invalid")
    if outcome not in {"success", "failure", "rejected"}:
        raise TelemetryError("log_outcome_invalid")
    record: dict[str, Any] = {
        "timestamp": timestamp,
        "environment": environment,
        "service": service,
        "version": version,
        "region": region,
        "severity": severity,
        "outcome": outcome,
    }
    context: TraceContext | None = None
    if traceparent:
        context = TraceContext.parse(traceparent)
        record["trace_id"] = context.trace_id
        record["span_id"] = context.span_id
    if request_id:
        record["request_id"] = request_id
    for key, value in (
        ("studio_id", studio_id),
        ("game_id", game_id),
        ("player_id", player_id),
        ("action_id", action_id),
        ("event_id", event_id),
        ("task_id", task_id),
        ("match_id", match_id),
        ("definition_digest", definition_digest),
    ):
        if value:
            record[key] = value
    if duration_ms is not None:
        record["duration_ms"] = duration_ms
    if outcome == "failure":
        if not error_code:
            raise TelemetryError("log_error_code_required")
        record["error_code"] = error_code
    missing = [field for field in LOG_REQUIRED_FIELDS if field not in record]
    if missing:
        raise TelemetryError("log_fields_missing")
    del context
    return record


def celery_trace_header(context: TraceContext | None) -> dict[str, str]:
    """Header block Celery carries with the task message."""
    if context is None:
        return {}
    return {"traceparent": context.format()}


def r2_trace_headers(context: TraceContext, *, request_id: str | None = None) -> dict[str, str]:
    """The trace headers attached to analytics object writes."""
    return inject_trace({"x-amz-request-id": request_id or new_span_id()}, context)
