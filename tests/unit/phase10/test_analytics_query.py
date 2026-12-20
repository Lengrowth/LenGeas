"""Phase 10 governed analytics query layer tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.analytics_api import create_analytics_router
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
    QueryError,
    QueryRequest,
    QueryScope,
    SavedMetric,
)

NOW = datetime(2026, 12, 21, 23, 0, 0, tzinfo=UTC)
CATALOG = load_analytics_catalog()
SECRET = b"query-secret"


class Principal:
    actor_id = "analyst-1"
    studio_id = "studio-1"

    class kind:
        value = "account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


def build_engine(
    *, games: tuple[str, ...] = ("game_1",)
) -> tuple[GovernedQueryEngine, InMemoryAnalyticsStore, InMemoryMetricRegistry, InMemoryQueryAudit]:
    store = InMemoryAnalyticsStore()
    ingestor = AnalyticsIngestor(CATALOG, InMemoryEventDedupe(), secret_provider=lambda: SECRET)
    publisher = PartitionPublisher(store, environment="development")
    events: list[dict[str, object]] = []
    for game in games:
        for hour in (20, 21, 22):
            for index in range(30):
                events.append(
                    {
                        "event_id": f"{game}-{hour}-{index}",
                        "event": "quest_event",
                        "environment": "development",
                        "game_id": game,
                        "player_id": f"player-{index}",
                        "occurred_at": NOW.replace(hour=hour),
                        "source": "client",
                        "payload": {"quest_id": f"quest_{index % 2}", "status": "started"},
                    }
                )
    ingested = [ingestor.ingest(event) for event in events]
    publisher.publish(ingested)
    metrics = InMemoryMetricRegistry()
    metrics.register(
        "studio-1",
        SavedMetric("quest_starts", "quest_event", "count", None, dimension="quest_id"),
    )
    audit = InMemoryQueryAudit()
    engine = GovernedQueryEngine(store, CATALOG, metrics, audit, clock=lambda: NOW)
    return engine, store, metrics, audit


def scope() -> QueryScope:
    return QueryScope("analyst-1", "studio-1", "game_1", "development")


def test_positive_query_aggregates_pruned_partitions() -> None:
    engine, store, _, audit = build_engine()
    result = engine.run(
        scope(),
        QueryRequest("quest_starts", NOW.replace(hour=20), NOW.replace(hour=22)),
    )
    # Only the two requested hours of game_1's quest partitions were read.
    assert len(result.partitions_scanned) == 2
    assert all("/20/" in key or "/21/" in key for key in result.partitions_scanned)
    cohorts = {c.dimension_value: c for c in result.cohorts}
    assert cohorts["quest_0"].value == 30.0
    assert cohorts["quest_1"].value == 30.0
    assert len(audit.entries()) == 1
    assert audit.entries()[0]["query_digest"] == result.query_digest
    del store


def test_positive_privacy_threshold_suppresses_small_cohorts() -> None:
    engine, _, _, _ = build_engine()
    # One hour of data: 15 events per quest cohort, below the threshold of 25.
    result = engine.run(
        scope(),
        QueryRequest("quest_starts", NOW.replace(hour=20), NOW.replace(hour=21)),
    )
    assert result.cohorts
    for cohort in result.cohorts:
        assert cohort.cohort_size == 15
        assert cohort.suppressed is True
        assert cohort.value is None


def test_positive_export_is_audited_and_content_scoped() -> None:
    engine, _, _, audit = build_engine()
    export = engine.export(
        scope(),
        QueryRequest("quest_starts", NOW.replace(hour=21), NOW.replace(hour=22)),
    )
    assert export.metric == "quest_starts"
    assert len(export.object_keys) == 1
    assert export.object_keys[0].startswith("development/game_1/2026-12-21/21/")
    entries = audit.entries()
    assert len(entries) == 1
    assert entries[0]["export_id"] == export.export_id


def test_negative_queries_fail_closed_on_scope_and_metrics() -> None:
    engine, _, metrics, _ = build_engine()
    with pytest.raises(QueryError, match="query_scope_required"):
        QueryScope("", "studio-1", "game_1", "development")
    with pytest.raises(QueryError, match="metric_not_registered"):
        engine.run(scope(), QueryRequest("nope", NOW.replace(hour=20), NOW.replace(hour=22)))
    with pytest.raises(QueryError, match="query_window_invalid"):
        engine.run(
            scope(), QueryRequest("quest_starts", NOW.replace(hour=22), NOW.replace(hour=20))
        )
    with pytest.raises(QueryError, match="metric_aggregation_invalid"):
        SavedMetric("bad", "quest_event", "median", None)
    with pytest.raises(QueryError, match="metric_field_required"):
        SavedMetric("bad", "quest_event", "sum", None)
    with pytest.raises(QueryError, match="metric_field_forbidden_for_count"):
        SavedMetric("bad", "quest_event", "count", "quest_id")
    # A metric registered for one studio is invisible to another studio.
    metrics.register(
        "studio-2",
        SavedMetric("other_studio_metric", "quest_event", "count", None),
    )
    with pytest.raises(QueryError, match="metric_not_registered"):
        engine.run(
            QueryScope("analyst-2", "studio-2", "game_1", "development"),
            QueryRequest("quest_starts", NOW.replace(hour=20), NOW.replace(hour=22)),
        )


def test_security_queries_never_cross_game_or_environment() -> None:
    engine, _, _, _ = build_engine(games=("game_1", "game_2"))
    other_game = QueryScope("analyst-1", "studio-1", "game_2", "development")
    result = engine.run(
        other_game,
        QueryRequest("quest_starts", NOW.replace(hour=20), NOW.replace(hour=22)),
    )
    assert all(key.startswith("development/game_2/") for key in result.partitions_scanned)
    production = QueryScope("analyst-1", "studio-1", "game_1", "production")
    result = engine.run(
        production,
        QueryRequest("quest_starts", NOW.replace(hour=20), NOW.replace(hour=22)),
    )
    assert result.partitions_scanned == ()
    for cohort in result.cohorts:
        assert cohort.suppressed


def test_positive_analytics_api_contract() -> None:
    engine, _, metrics, _ = build_engine()
    app = FastAPI()
    app.include_router(create_analytics_router(engine, metrics, trusted, environment="development"))
    client = TestClient(app)
    client.state = {"engine": engine}  # type: ignore[assignment]
    response = client.post(
        "/api/v1/studios/studio-1/games/game_1/analytics/query",
        json={
            "metric": "quest_starts",
            "start_hour": NOW.replace(hour=20).isoformat(),
            "end_hour": NOW.replace(hour=22).isoformat(),
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["metric"] == "quest_starts"
    assert len(body["partitions_scanned"]) == 2
    assert all(cohort["cohort_size"] >= 1 for cohort in body["cohorts"])

    listed = client.get("/api/v1/studios/studio-1/games/game_1/analytics/metrics")
    assert listed.status_code == 200
    assert listed.json()["metrics"][0]["name"] == "quest_starts"

    exported = client.post(
        "/api/v1/studios/studio-1/games/game_1/analytics/export",
        json={
            "metric": "quest_starts",
            "start_hour": NOW.replace(hour=20).isoformat(),
            "end_hour": NOW.replace(hour=21).isoformat(),
        },
    )
    assert exported.status_code == 202
    assert exported.json()["object_keys"]


def test_security_api_scope_is_enforced() -> None:
    engine, _, metrics, _ = build_engine()

    async def untrusted() -> tuple[Principal, None]:
        raise RuntimeError("no credentials")

    app = FastAPI()
    app.include_router(create_analytics_router(engine, metrics, trusted, environment="development"))
    failing = FastAPI()
    failing.include_router(
        create_analytics_router(engine, metrics, untrusted, environment="development")
    )
    client = TestClient(app)
    other_studio = client.post(
        "/api/v1/studios/studio-2/games/game_1/analytics/query",
        json={
            "metric": "quest_starts",
            "start_hour": NOW.replace(hour=20).isoformat(),
            "end_hour": NOW.replace(hour=22).isoformat(),
        },
    )
    assert other_studio.status_code == 403
    assert other_studio.json()["detail"]["code"] == "studio_scope_mismatch"
    unauthenticated = TestClient(failing).get(
        "/api/v1/studios/studio-1/games/game_1/analytics/metrics",
    )
    assert unauthenticated.status_code == 401
    bad_metric = client.post(
        "/api/v1/studios/studio-1/games/game_1/analytics/query",
        json={
            "metric": "unknown_metric",
            "start_hour": NOW.replace(hour=20).isoformat(),
            "end_hour": NOW.replace(hour=22).isoformat(),
        },
    )
    assert bad_metric.status_code == 404
    assert bad_metric.json()["detail"]["code"] == "metric_not_registered"


def test_bounded_performance_query_prunes_instead_of_scanning() -> None:
    engine, store, _, _ = build_engine()
    reads = {"count": 0}
    original_get = store.get

    def counting_get(key: str) -> bytes:
        reads["count"] += 1
        return original_get(key)

    store.get = counting_get  # type: ignore[method-assign]
    for _ in range(5):
        engine.run(
            scope(),
            QueryRequest("quest_starts", NOW.replace(hour=20), NOW.replace(hour=21)),
        )
    # Five queries over three hours of stored partitions read exactly one
    # partition each: pruning means reads scale with the window, not the data.
    assert reads["count"] == 5
    duration_bound = timedelta(seconds=5)
    del duration_bound
