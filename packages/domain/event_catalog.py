"""Checked-in event catalog loading, validation, and schema digests."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

CATALOG_PATH = Path("packages/schemas/events/catalog.yaml")
PARTITION_CLASSES = frozenset({"player", "match", "none"})
PII_CLASSES = frozenset({"none", "pseudonymous", "identifying"})
PAYLOAD_TYPES = frozenset({"string", "integer", "number", "boolean", "object", "array"})


class EventCatalogError(ValueError):
    """The event catalog or a queried event violated the catalog contract."""


@dataclass(frozen=True, slots=True)
class CatalogEvent:
    type: str
    producer: str
    consumers: tuple[str, ...]
    partition: str
    retention_days: int
    pii_class: str
    analytics: str | None
    owner: str
    dashboard: str
    replay: str
    payload_schema: Mapping[str, str]
    schema_digest: str

    @property
    def domain(self) -> str:
        return self.type.split(".", 1)[0]


@dataclass(frozen=True, slots=True)
class EventCatalog:
    events: Mapping[str, CatalogEvent]
    domains: tuple[str, ...]
    topic_template: str
    dead_letter_topic_template: str
    replay_procedures: Mapping[str, str]
    digest: str

    def event(self, event_type: str) -> CatalogEvent:
        found = self.events.get(event_type)
        if found is None:
            raise EventCatalogError("event_type_not_registered")
        return found

    def topic(self, environment: str, domain: str) -> str:
        if domain not in self.domains:
            raise EventCatalogError("topic_domain_not_registered")
        return self.topic_template.format(environment=environment, domain=domain)

    def dead_letter_topic(self, environment: str, domain: str) -> str:
        if domain not in self.domains:
            raise EventCatalogError("topic_domain_not_registered")
        return self.dead_letter_topic_template.format(environment=environment, domain=domain)


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _schema_digest(event_type: str, payload_schema: Mapping[str, str]) -> str:
    return hashlib.sha256(
        _canonical_bytes({"type": event_type, "payload_schema": dict(payload_schema)})
    ).hexdigest()


def _validate_event_type(event_type: str) -> None:
    parts = event_type.split(".")
    if (
        len(parts) < 3
        or not parts[-1].startswith("v")
        or not parts[-1][1:].isdigit()
        or not all(
            part and part.replace("_", "").isalnum() and part[0].islower() for part in parts[:-1]
        )
    ):
        raise EventCatalogError("event_type_invalid")


def load_catalog(path: Path | str | None = None) -> EventCatalog:
    """Load and fully validate the checked-in event catalog."""
    import re

    source = _default_catalog_path() if path is None else Path(path)
    text = source.read_text(encoding="utf-8")
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise EventCatalogError("catalog_yaml_invalid") from error
    if not isinstance(document, dict):
        raise EventCatalogError("catalog_document_invalid")

    domains = tuple(str(domain) for domain in document.get("domains", []))
    domain_pattern = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
    if not domains or any(not domain_pattern.fullmatch(domain) for domain in domains):
        raise EventCatalogError("catalog_domain_invalid")
    if len(set(domains)) != len(domains):
        raise EventCatalogError("catalog_domain_duplicate")

    topic_template = str(document.get("topic_template", ""))
    dead_letter_template = str(document.get("dead_letter_topic_template", ""))
    if "{environment}" not in topic_template or "{domain}" not in topic_template:
        raise EventCatalogError("catalog_topic_template_invalid")
    if "{environment}" not in dead_letter_template or "{domain}" not in dead_letter_template:
        raise EventCatalogError("catalog_topic_template_invalid")
    replay_procedures = {
        str(key): str(value) for key, value in dict(document.get("replay_procedures", {})).items()
    }
    if not replay_procedures:
        raise EventCatalogError("catalog_replay_procedures_missing")
    events: dict[str, CatalogEvent] = {}
    for raw in document.get("events", []):
        if not isinstance(raw, dict):
            raise EventCatalogError("catalog_entry_invalid")
        event_type = str(raw.get("type", ""))
        _validate_event_type(event_type)
        if event_type in events:
            raise EventCatalogError("catalog_event_duplicate")
        consumers = tuple(str(value) for value in raw.get("consumers", []))
        if not consumers or len(set(consumers)) != len(consumers):
            raise EventCatalogError("catalog_consumers_invalid")
        partition = str(raw.get("partition", ""))
        if partition not in PARTITION_CLASSES:
            raise EventCatalogError("catalog_partition_invalid")
        retention_days = int(raw.get("retention_days", 0))
        if retention_days < 1 or retention_days > 3650:
            raise EventCatalogError("catalog_retention_invalid")
        pii_class = str(raw.get("pii_class", ""))
        if pii_class not in PII_CLASSES:
            raise EventCatalogError("catalog_pii_class_invalid")
        analytics = raw.get("analytics")
        if analytics is not None and not isinstance(analytics, str):
            raise EventCatalogError("catalog_analytics_invalid")
        replay = str(raw.get("replay", ""))
        if replay not in replay_procedures:
            raise EventCatalogError("catalog_replay_not_registered")
        payload_schema = {
            str(key): str(value) for key, value in dict(raw.get("payload_schema", {})).items()
        }
        if any(value not in PAYLOAD_TYPES for value in payload_schema.values()):
            raise EventCatalogError("catalog_payload_type_invalid")
        events[event_type] = CatalogEvent(
            event_type,
            str(raw.get("producer", "")) or "unknown",
            consumers,
            partition,
            retention_days,
            pii_class,
            str(analytics) if analytics is not None else None,
            str(raw.get("owner", "")) or "platform_operations_owner",
            str(raw.get("dashboard", "")) or "platform",
            replay,
            payload_schema,
            _schema_digest(event_type, payload_schema),
        )
        if events[event_type].domain not in domains:
            raise EventCatalogError("catalog_event_domain_unregistered")
    if not events:
        raise EventCatalogError("catalog_events_missing")

    digest_input = {
        "topic_template": topic_template,
        "dead_letter_topic_template": dead_letter_template,
        "domains": list(domains),
        "events": [
            {
                key: value
                for key, value in {
                    "type": event.type,
                    "producer": event.producer,
                    "consumers": list(event.consumers),
                    "partition": event.partition,
                    "retention_days": event.retention_days,
                    "pii_class": event.pii_class,
                    "analytics": event.analytics,
                    "owner": event.owner,
                    "dashboard": event.dashboard,
                    "replay": event.replay,
                    "payload_schema": dict(event.payload_schema),
                }.items()
            }
            for event in (events[key] for key in sorted(events))
        ],
    }
    digest = hashlib.sha256(_canonical_bytes(digest_input)).hexdigest()
    return EventCatalog(
        events,
        domains,
        topic_template,
        dead_letter_template,
        replay_procedures,
        digest,
    )


def _default_catalog_path() -> Path:
    root = Path(__file__).resolve().parents[2]
    return root / CATALOG_PATH


def validate_payload(event: CatalogEvent, payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """Type-check a payload against the catalog payload schema (best-effort classes)."""
    type_checks = {
        "string": (str,),
        "integer": (int,),
        "number": (int, float),
        "boolean": (bool,),
        "object": (dict,),
        "array": (list, tuple),
    }
    for key, declared in event.payload_schema.items():
        if key not in payload:
            raise EventCatalogError("payload_field_missing")
        value = payload[key]
        if not isinstance(value, type_checks[declared]) or (
            declared == "integer" and isinstance(value, bool)
        ):
            raise EventCatalogError("payload_field_type_mismatch")
    return payload
