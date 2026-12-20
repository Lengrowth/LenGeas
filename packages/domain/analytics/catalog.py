"""Standard analytics event catalog loading and validation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

CATALOG_PATH = Path("packages/schemas/analytics/catalog.yaml")
FIELD_TYPES = frozenset({"string", "integer", "number", "boolean", "object", "array"})
TRUSTED_SOURCES = frozenset({"client", "server"})


class AnalyticsCatalogError(ValueError):
    """The analytics catalog or a queried event violated the contract."""


@dataclass(frozen=True, slots=True)
class AnalyticsEventSpec:
    name: str
    domain: str
    trusted_sources: frozenset[str]
    fields: dict[str, str]

    @property
    def schema_digest(self) -> str:
        return hashlib.sha256(
            json.dumps(
                {"name": self.name, "fields": self.fields},
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class BusinessMapping:
    business_event: str
    analytics_event: str
    field_map: dict[str, str]


@dataclass(frozen=True, slots=True)
class AnalyticsCatalog:
    events: dict[str, AnalyticsEventSpec]
    privacy_threshold: int
    retention_days: int
    pseudonym_secret_name: str
    digest: str
    business_mappings: dict[str, BusinessMapping]

    def event(self, name: str) -> AnalyticsEventSpec:
        found = self.events.get(name)
        if found is None:
            raise AnalyticsCatalogError("analytics_event_not_registered")
        return found

    def mapping(self, business_event: str) -> BusinessMapping:
        found = self.business_mappings.get(business_event)
        if found is None:
            raise AnalyticsCatalogError("analytics_mapping_not_registered")
        return found


def load_analytics_catalog(path: Path | str | None = None) -> AnalyticsCatalog:
    source = Path(__file__).resolve().parents[3] / CATALOG_PATH if path is None else Path(path)
    try:
        document = yaml.safe_load(source.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise AnalyticsCatalogError("analytics_catalog_yaml_invalid") from error
    if not isinstance(document, dict):
        raise AnalyticsCatalogError("analytics_catalog_document_invalid")
    threshold = int(document.get("privacy_threshold", 0))
    if threshold < 1:
        raise AnalyticsCatalogError("analytics_privacy_threshold_invalid")
    retention = int(document.get("retention_days", 0))
    if retention < 1:
        raise AnalyticsCatalogError("analytics_retention_invalid")
    secret_name = str(document.get("pseudonym_secret_name", ""))
    if not secret_name or "SECRET" not in secret_name.upper():
        raise AnalyticsCatalogError("analytics_secret_name_invalid")
    events: dict[str, AnalyticsEventSpec] = {}
    for raw in document.get("events", []):
        if not isinstance(raw, dict):
            raise AnalyticsCatalogError("analytics_catalog_entry_invalid")
        name = str(raw.get("name", ""))
        if not name or not name.replace("_", "").isalnum() or not name.islower():
            raise AnalyticsCatalogError("analytics_event_name_invalid")
        if name in events:
            raise AnalyticsCatalogError("analytics_event_duplicate")
        sources = frozenset(str(value) for value in raw.get("trusted_sources", []))
        if not sources or not sources <= TRUSTED_SOURCES:
            raise AnalyticsCatalogError("analytics_event_sources_invalid")
        fields = {str(key): str(value) for key, value in dict(raw.get("fields", {})).items()}
        if not fields or any(value not in FIELD_TYPES for value in fields.values()):
            raise AnalyticsCatalogError("analytics_event_fields_invalid")
        events[name] = AnalyticsEventSpec(name, str(raw.get("domain", "")), sources, fields)
    if not events:
        raise AnalyticsCatalogError("analytics_catalog_events_missing")
    mappings: dict[str, BusinessMapping] = {}
    for raw in document.get("business_mappings", []):
        if not isinstance(raw, dict):
            raise AnalyticsCatalogError("analytics_mapping_invalid")
        business_event = str(raw.get("business_event", ""))
        analytics_event = str(raw.get("analytics_event", ""))
        if business_event in mappings:
            raise AnalyticsCatalogError("analytics_mapping_duplicate")
        if analytics_event not in events:
            raise AnalyticsCatalogError("analytics_mapping_target_unregistered")
        field_map = {str(key): str(value) for key, value in dict(raw.get("field_map", {})).items()}
        target = events[analytics_event]
        if set(field_map) != set(target.fields):
            raise AnalyticsCatalogError("analytics_mapping_fields_invalid")
        for expression in field_map.values():
            if not (
                expression.startswith("payload:")
                or expression.startswith("literal:")
                or expression.startswith("envelope:")
            ):
                raise AnalyticsCatalogError("analytics_mapping_expression_invalid")
        mappings[business_event] = BusinessMapping(business_event, analytics_event, field_map)
    digest = hashlib.sha256(
        json.dumps(
            {
                "events": [
                    {"name": name, "fields": events[name].fields} for name in sorted(events)
                ],
                "business_mappings": [
                    {
                        "business_event": name,
                        "analytics_event": mappings[name].analytics_event,
                        "field_map": mappings[name].field_map,
                    }
                    for name in sorted(mappings)
                ],
                "privacy_threshold": threshold,
                "retention_days": retention,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return AnalyticsCatalog(events, threshold, retention, secret_name, digest, mappings)


def validate_fields(spec: AnalyticsEventSpec, payload: dict[str, Any]) -> None:
    """Structural field check; extra fields are rejected (PII discipline)."""
    type_checks: dict[str, tuple[type[Any], ...]] = {
        "string": (str,),
        "integer": (int,),
        "number": (int, float),
        "boolean": (bool,),
        "object": (dict,),
        "array": (list, tuple),
    }
    for key, declared in spec.fields.items():
        if key not in payload:
            raise AnalyticsCatalogError("analytics_field_missing")
        if not isinstance(payload[key], type_checks[declared]) or (
            declared == "integer" and isinstance(payload[key], bool)
        ):
            raise AnalyticsCatalogError("analytics_field_type_mismatch")
    for key in payload:
        if key not in spec.fields:
            raise AnalyticsCatalogError("analytics_field_unregistered")
