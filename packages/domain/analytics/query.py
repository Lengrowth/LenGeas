"""Governed analytics queries: scoping, pruning, suppression, and audit."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from packages.domain.analytics.catalog import AnalyticsCatalog
from packages.domain.analytics.partitions import AnalyticsObjectSink, read_partition

AGGREGATIONS = frozenset({"count", "sum", "average", "minimum", "maximum"})


class QueryError(ValueError):
    """A governed query violated its scope, metric, or privacy contract."""


@dataclass(frozen=True, slots=True)
class QueryScope:
    actor_id: str
    studio_id: str
    game_id: str
    environment: str

    def __post_init__(self) -> None:
        if not self.actor_id or not self.studio_id or not self.game_id or not self.environment:
            raise QueryError("query_scope_required")


@dataclass(frozen=True, slots=True)
class SavedMetric:
    name: str
    analytics_event: str
    aggregation: str
    field: str | None
    dimension: str | None = None

    def __post_init__(self) -> None:
        if not self.name or len(self.name) > 128:
            raise QueryError("metric_name_invalid")
        if self.aggregation not in AGGREGATIONS:
            raise QueryError("metric_aggregation_invalid")
        if self.aggregation != "count" and not self.field:
            raise QueryError("metric_field_required")
        if self.aggregation == "count" and self.field is not None:
            raise QueryError("metric_field_forbidden_for_count")


@dataclass(frozen=True, slots=True)
class QueryRequest:
    metric: str
    start_hour: datetime
    end_hour: datetime

    def __post_init__(self) -> None:
        if self.end_hour <= self.start_hour:
            raise QueryError("query_window_invalid")


@dataclass(frozen=True, slots=True)
class CohortResult:
    dimension_value: str | None
    value: float | None
    cohort_size: int
    suppressed: bool


@dataclass(frozen=True, slots=True)
class QueryResult:
    metric: str
    scope: QueryScope
    partitions_scanned: tuple[str, ...]
    cohorts: tuple[CohortResult, ...]
    query_digest: str
    executed_at: str


@dataclass(frozen=True, slots=True)
class ExportRecord:
    export_id: str
    scope: QueryScope
    metric: str
    object_keys: tuple[str, ...]
    digest: str
    created_at: str


class MetricRegistry(Protocol):
    def metric(self, studio_id: str, name: str) -> SavedMetric | None: ...


class InMemoryMetricRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._metrics: dict[tuple[str, str], SavedMetric] = {}

    def register(self, studio_id: str, metric: SavedMetric) -> None:
        with self._lock:
            self._metrics[(studio_id, metric.name)] = metric

    def metric(self, studio_id: str, name: str) -> SavedMetric | None:
        with self._lock:
            return self._metrics.get((studio_id, name))

    def names(self, studio_id: str) -> list[dict[str, str | None]]:
        with self._lock:
            return [
                {
                    "name": metric.name,
                    "analytics_event": metric.analytics_event,
                    "aggregation": metric.aggregation,
                    "field": metric.field,
                    "dimension": metric.dimension,
                }
                for (_studio, _), metric in sorted(self._metrics.items())
                if _studio == studio_id
            ]


class QueryAudit(Protocol):
    def record(self, entry: Mapping[str, Any]) -> None: ...
    def entries(self) -> tuple[Mapping[str, Any], ...]: ...


class InMemoryQueryAudit:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: list[Mapping[str, Any]] = []

    def record(self, entry: Mapping[str, Any]) -> None:
        with self._lock:
            self._entries.append(dict(entry))

    def entries(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._entries)


class GovernedQueryEngine:
    """Aggregate pruned partitions under studio scope and privacy suppression."""

    def __init__(
        self,
        store: AnalyticsObjectSink,
        catalog: AnalyticsCatalog,
        metrics: MetricRegistry,
        audit: QueryAudit,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._store = store
        self._catalog = catalog
        self._metrics = metrics
        self._audit = audit
        self._clock = clock
        self._threshold = catalog.privacy_threshold

    def run(self, scope: QueryScope, request: QueryRequest) -> QueryResult:
        metric = self._metrics.metric(scope.studio_id, request.metric)
        if metric is None:
            raise QueryError("metric_not_registered")
        self._catalog.event(metric.analytics_event)
        partitions = self._prune(scope, request)
        rows: list[dict[str, Any]] = []
        for object_key in partitions:
            for row in read_partition(self._store, object_key):
                if request.start_hour <= self._row_time(row) < request.end_hour:
                    rows.append(row)
        cohorts = self._aggregate(metric, rows)
        digest = self._digest(scope, request, partitions)
        executed = self._clock()
        self._audit.record(
            {
                "actor_id": scope.actor_id,
                "studio_id": scope.studio_id,
                "game_id": scope.game_id,
                "metric": metric.name,
                "window": [
                    request.start_hour.isoformat(),
                    request.end_hour.isoformat(),
                ],
                "partitions": list(partitions),
                "query_digest": digest,
                "executed_at": executed.isoformat(),
            }
        )
        return QueryResult(metric.name, scope, partitions, cohorts, digest, executed.isoformat())

    def export(self, scope: QueryScope, request: QueryRequest) -> ExportRecord:
        """Audited export of the pruned partitions backing one metric window."""
        metric = self._metrics.metric(scope.studio_id, request.metric)
        if metric is None:
            raise QueryError("metric_not_registered")
        partitions = self._prune(scope, request)
        created = self._clock()
        from packages.domain.ids import new_uuid7

        export_id = new_uuid7()
        digest = self._digest(scope, request, partitions)
        self._audit.record(
            {
                "actor_id": scope.actor_id,
                "studio_id": scope.studio_id,
                "game_id": scope.game_id,
                "metric": metric.name,
                "export_id": export_id,
                "partitions": list(partitions),
                "export_digest": digest,
                "executed_at": created.isoformat(),
            }
        )
        return ExportRecord(export_id, scope, metric.name, partitions, digest, created.isoformat())

    def _prune(self, scope: QueryScope, request: QueryRequest) -> tuple[str, ...]:
        """Partition pruning: only the requested hour range is ever read."""
        from datetime import timedelta

        metric = self._metrics.metric(scope.studio_id, request.metric)
        if metric is None:
            raise QueryError("metric_not_registered")
        days: list[str] = []
        cursor = request.start_hour.date()
        while cursor <= request.end_hour.date():
            days.append(str(cursor))
            cursor = cursor + timedelta(days=1)
        keys: list[str] = []
        for day in days:
            prefix = f"{scope.environment}/{scope.game_id}/{day}/"
            for key in self._store.keys(prefix):
                parts = key.split("/")
                hour = int(parts[3])
                if parts[4] != metric.analytics_event:
                    continue
                slot = datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00")
                if request.start_hour <= slot < request.end_hour:
                    keys.append(key)
        return tuple(sorted(keys))

    def _row_time(self, row: Mapping[str, Any]) -> datetime:
        return datetime.fromisoformat(str(row["occurred_at"]))

    def _aggregate(
        self, metric: SavedMetric, rows: list[dict[str, Any]]
    ) -> tuple[CohortResult, ...]:
        groups: dict[str | None, list[Mapping[str, Any]]] = {}
        dimension_field = f"payload_{metric.dimension}" if metric.dimension else None
        for row in rows:
            key: str | None = None
            if dimension_field is not None:
                key = str(row.get(dimension_field))
            groups.setdefault(key, []).append(row)
        if not groups:
            return (CohortResult(None if dimension_field is None else "", None, 0, True),)
        results: list[CohortResult] = []
        for key in sorted(groups, key=lambda value: (value is None, str(value))):
            cohort = groups[key]
            size = len(cohort)
            suppressed = size < self._threshold
            value: float | None = None
            if not suppressed:
                value = self._value(metric, cohort)
            results.append(CohortResult(key, value, size, suppressed))
        return tuple(results)

    def _value(self, metric: SavedMetric, cohort: list[Mapping[str, Any]]) -> float:
        if metric.aggregation == "count":
            return float(len(cohort))
        field = f"payload_{metric.field}"
        values = [float(row[field]) for row in cohort]
        if metric.aggregation == "sum":
            return sum(values)
        if metric.aggregation == "average":
            return sum(values) / len(values)
        if metric.aggregation == "minimum":
            return min(values)
        return max(values)

    def _digest(self, scope: QueryScope, request: QueryRequest, partitions: Iterable[str]) -> str:
        payload = json.dumps(
            {
                "studio_id": scope.studio_id,
                "game_id": scope.game_id,
                "metric": request.metric,
                "window": [request.start_hour.isoformat(), request.end_hour.isoformat()],
                "partitions": sorted(partitions),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()
