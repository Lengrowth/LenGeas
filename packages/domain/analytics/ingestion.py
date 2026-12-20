"""Analytics event validation, PII rejection, dedupe, and batching.

Client events are explicitly marked untrusted; server-authored business
events are the authority for economy and purchase analysis. Player IDs
are pseudonymized per environment before anything is buffered, and
forbidden PII never enters the pipeline.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from packages.domain.analytics.catalog import (
    AnalyticsCatalog,
    AnalyticsCatalogError,
    validate_fields,
)
from packages.domain.analytics.pseudonymize import pseudonym_player_id

SCHEMA_MAJOR = 1
FORBIDDEN_PII_MARKERS = (
    "email",
    "phone",
    "phonenumber",
    "ipaddress",
    "ip_",
    "address",
    "firstname",
    "lastname",
    "fullname",
    "realname",
    "username",
    "token",
    "password",
    "secret",
    "credential",
    "apikey",
    "devicekey",
    "geolocation",
    "latitude",
    "longitude",
)


class AnalyticsError(ValueError):
    """An analytics ingestion violated its schema, privacy, or dedupe contract."""


def _pii_key(key: object) -> bool:
    normalized = str(key).lower().replace("-", "_")
    return any(marker in normalized for marker in FORBIDDEN_PII_MARKERS)


def _scan_pii(value: Any, path: str = "") -> list[str]:
    findings: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{path}.{key}" if path else str(key)
            if _pii_key(key):
                findings.append(child)
            findings.extend(_scan_pii(item, child))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            findings.extend(_scan_pii(item, f"{path}[{index}]"))
    return findings


@dataclass(frozen=True, slots=True)
class IngestedEvent:
    event_id: str
    analytics_event: str
    environment: str
    game_id: str
    player_pseudonym: str
    occurred_at: datetime
    trusted: bool
    source: str
    payload: Mapping[str, Any]
    schema_major: int = SCHEMA_MAJOR


class EventDedupe(Protocol):
    def record_once(self, event_id: str) -> bool: ...


class InMemoryEventDedupe:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._seen: set[str] = set()

    def record_once(self, event_id: str) -> bool:
        with self._lock:
            if event_id in self._seen:
                return False
            self._seen.add(event_id)
            return True


class CustomSchemaRegistry(Protocol):
    def schema_for(self, game_id: str, event_name: str) -> Mapping[str, str] | None: ...


class InMemoryCustomSchemaRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._schemas: dict[tuple[str, str], dict[str, str]] = {}

    def register(self, game_id: str, event_name: str, fields: Mapping[str, str]) -> None:
        if not event_name.startswith("custom_"):
            raise AnalyticsError("custom_event_name_invalid")
        with self._lock:
            self._schemas[(game_id, event_name)] = dict(fields)

    def schema_for(self, game_id: str, event_name: str) -> Mapping[str, str] | None:
        with self._lock:
            return self._schemas.get((game_id, event_name))


class AnalyticsIngestor:
    """Validate, classify, pseudonymize, and dedupe analytics events."""

    def __init__(
        self,
        catalog: AnalyticsCatalog,
        dedupe: EventDedupe,
        *,
        secret_provider: Callable[[], bytes],
        custom_schemas: CustomSchemaRegistry | None = None,
    ) -> None:
        self._catalog = catalog
        self._dedupe = dedupe
        self._secret_provider = secret_provider
        self._custom = custom_schemas or InMemoryCustomSchemaRegistry()
        self._lock = threading.RLock()

    def ingest_business_envelope(
        self, envelope: Mapping[str, Any], *, environment: str
    ) -> IngestedEvent:
        """Map a committed business event from the broker stream into analytics.

        Business events are always server-sourced (trusted) and are the
        authority for economy and purchase analysis; the mapping table is
        the only path from the broker envelope into the lake.
        """
        from datetime import datetime as _datetime

        business_type = str(envelope.get("type", ""))
        try:
            mapping = self._catalog.mapping(business_type)
        except AnalyticsCatalogError as error:
            raise AnalyticsError("analytics_mapping_not_registered") from error
        payload: dict[str, Any] = {}
        for field, expression in mapping.field_map.items():
            if expression.startswith("literal:"):
                payload[field] = expression.removeprefix("literal:")
            elif expression.startswith("payload:"):
                payload[field] = dict(envelope.get("payload", {})).get(
                    expression.removeprefix("payload:")
                )
            else:
                payload[field] = envelope.get(expression.removeprefix("envelope:"))
        occurred_raw = envelope.get("occurred_at")
        if isinstance(occurred_raw, _datetime):
            occurred_at = occurred_raw
        else:
            occurred_at = _datetime.fromisoformat(str(occurred_raw).replace("Z", "+00:00"))
        raw: dict[str, Any] = {
            "event_id": envelope.get("event_id"),
            "event": mapping.analytics_event,
            "environment": environment,
            "game_id": envelope.get("game_id"),
            "player_id": envelope.get("player_id"),
            "occurred_at": occurred_at,
            "source": "server",
            "payload": payload,
        }
        return self.ingest(raw)

    def ingest(self, raw: Mapping[str, Any]) -> IngestedEvent:
        event_id = str(raw.get("event_id", ""))
        if not event_id:
            raise AnalyticsError("analytics_event_id_required")
        game_id = str(raw.get("game_id", ""))
        if not game_id:
            raise AnalyticsError("analytics_game_required")
        player_id = str(raw.get("player_id", ""))
        if not player_id:
            raise AnalyticsError("analytics_player_required")
        environment = str(raw.get("environment", ""))
        if not environment:
            raise AnalyticsError("analytics_environment_required")
        occurred_at = raw.get("occurred_at")
        if not isinstance(occurred_at, datetime):
            raise AnalyticsError("analytics_time_required")
        source = str(raw.get("source", "client")).lower()
        if source not in {"client", "server"}:
            raise AnalyticsError("analytics_source_invalid")
        event_name = str(raw.get("event", ""))
        payload = dict(raw.get("payload", {}))
        pii = _scan_pii(payload)
        if pii:
            raise AnalyticsError("analytics_pii_forbidden")
        try:
            spec = self._catalog.event(event_name)
        except AnalyticsCatalogError as error:
            custom = self._custom.schema_for(game_id, event_name)
            if custom is None:
                raise AnalyticsError("analytics_event_not_registered") from error
            for key, _declared in custom.items():
                if key not in payload:
                    raise AnalyticsError("analytics_field_missing") from error
            trusted = source == "server"
        else:
            if source not in spec.trusted_sources:
                raise AnalyticsError("analytics_source_not_permitted")
            try:
                validate_fields(spec, payload)
            except AnalyticsCatalogError as error:
                raise AnalyticsError(str(error)) from error
            trusted = source == "server"
        # Dedupe happens only after validation: rejected events never occupy
        # the dedupe namespace.
        if not self._dedupe.record_once(event_id):
            raise AnalyticsError("analytics_duplicate_event")
        with self._lock:
            secret = self._secret_provider()
        pseudonym = pseudonym_player_id(environment, player_id, secret)
        return IngestedEvent(
            event_id,
            event_name,
            environment,
            game_id,
            pseudonym,
            occurred_at,
            trusted,
            source,
            dict(payload),
        )


@dataclass(frozen=True, slots=True)
class BatchRejection:
    event_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class BatchResult:
    accepted: tuple[IngestedEvent, ...]
    rejected: tuple[BatchRejection, ...]


class AnalyticsBatch:
    """Buffer ingested events and expose them grouped by hourly partition."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._events: list[IngestedEvent] = []

    def add(self, event: IngestedEvent) -> None:
        with self._lock:
            self._events.append(event)

    def ingest(
        self, ingestor: AnalyticsIngestor, raw_events: list[Mapping[str, Any]]
    ) -> BatchResult:
        accepted: list[IngestedEvent] = []
        rejected: list[BatchRejection] = []
        for raw in raw_events:
            try:
                accepted.append(ingestor.ingest(raw))
            except AnalyticsError as error:
                rejected.append(BatchRejection(str(raw.get("event_id", "")), str(error)))
        with self._lock:
            self._events.extend(accepted)
        return BatchResult(tuple(accepted), tuple(rejected))

    def events(self) -> tuple[IngestedEvent, ...]:
        with self._lock:
            return tuple(self._events)

    def flush(self) -> tuple[IngestedEvent, ...]:
        with self._lock:
            flushed = tuple(self._events)
            self._events.clear()
            return flushed

    def __len__(self) -> int:
        with self._lock:
            return len(self._events)
