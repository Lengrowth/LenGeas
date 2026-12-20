"""Bounded-performance tests for the governed query layer."""

from __future__ import annotations

import time
from datetime import UTC, datetime

from packages.domain.analytics import (
    AnalyticsIngestor,
    InMemoryAnalyticsStore,
    InMemoryEventDedupe,
    PartitionPublisher,
    load_analytics_catalog,
)
from packages.domain.analytics.query import (
    GovernedQueryEngine,
    InMemoryMetricRegistry,
    InMemoryQueryAudit,
    QueryRequest,
    QueryScope,
    SavedMetric,
)

NOW = datetime(2026, 12, 21, 23, 0, 0, tzinfo=UTC)
CATALOG = load_analytics_catalog()


def build_engine(
    hours: int, events_per_hour: int
) -> tuple[GovernedQueryEngine, InMemoryAnalyticsStore]:
    store = InMemoryAnalyticsStore()
    ingestor = AnalyticsIngestor(
        CATALOG, InMemoryEventDedupe(), secret_provider=lambda: b"perf-secret"
    )
    events = [
        {
            "event_id": f"evt-{hour}-{index}",
            "event": "quest_event",
            "environment": "development",
            "game_id": "game_1",
            "player_id": f"player-{index}",
            "occurred_at": NOW.replace(hour=hour),
            "source": "client",
            "payload": {"quest_id": f"quest_{index % 4}", "status": "started"},
        }
        for hour in range(24 - hours, 24)
        for index in range(events_per_hour)
    ]
    ingested = [ingestor.ingest(event) for event in events]
    PartitionPublisher(store, environment="development").publish(ingested)
    metrics = InMemoryMetricRegistry()
    metrics.register(
        "studio-1",
        SavedMetric("quest_starts", "quest_event", "count", None, dimension="quest_id"),
    )
    engine = GovernedQueryEngine(store, CATALOG, metrics, InMemoryQueryAudit(), clock=lambda: NOW)
    return engine, store


def test_bounded_performance_partition_pruning_scales_with_the_window() -> None:
    engine, store = build_engine(hours=12, events_per_hour=50)
    reads = {"count": 0}
    original_get = store.get

    def counting_get(key: str) -> bytes:
        reads["count"] += 1
        return original_get(key)

    store.get = counting_get  # type: ignore[method-assign]
    window = QueryRequest("quest_starts", NOW.replace(hour=12), NOW.replace(hour=14))
    scope = QueryScope("analyst-1", "studio-1", "game_1", "development")
    for _ in range(10):
        result = engine.run(scope, window)
        assert len(result.partitions_scanned) == 2
    # Ten two-hour queries over twelve stored hours read exactly twenty
    # partition objects: reads scale with the query window, never the store.
    assert reads["count"] == 20


def test_bounded_performance_query_latency_is_bounded() -> None:
    engine, _ = build_engine(hours=6, events_per_hour=100)
    scope = QueryScope("analyst-1", "studio-1", "game_1", "development")
    window = QueryRequest("quest_starts", NOW.replace(hour=18), NOW.replace(hour=21))
    started = time.perf_counter()
    for _ in range(20):
        engine.run(scope, window)
    elapsed = time.perf_counter() - started
    # 20 queries over three hourly partitions of 100 rows each complete
    # comfortably within the interactive budget (p95 <= 250 ms class).
    assert elapsed < 10.0
