"""Governed analytics API contract tests over an authenticated TestClient."""

from __future__ import annotations

from datetime import UTC, datetime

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
    SavedMetric,
)

NOW = datetime(2026, 12, 21, 23, 0, 0, tzinfo=UTC)
CATALOG = load_analytics_catalog()


class Principal:
    actor_id = "analyst-1"
    studio_id = "studio-1"

    class kind:
        value = "account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


async def untrusted() -> tuple[Principal, None]:
    raise RuntimeError("no credentials")


def build_client() -> tuple[TestClient, InMemoryMetricRegistry]:
    store = InMemoryAnalyticsStore()
    ingestor = AnalyticsIngestor(
        CATALOG, InMemoryEventDedupe(), secret_provider=lambda: b"contract-secret"
    )
    ingested = [
        ingestor.ingest(
            {
                "event_id": f"evt-{index}",
                "event": "quest_event",
                "environment": "development",
                "game_id": "game_1",
                "player_id": f"player-{index}",
                "occurred_at": NOW.replace(hour=20),
                "source": "client",
                "payload": {"quest_id": "quest_intro", "status": "started"},
            }
        )
        for index in range(30)
    ]
    PartitionPublisher(store, environment="development").publish(ingested)
    metrics = InMemoryMetricRegistry()
    metrics.register(
        "studio-1",
        SavedMetric("quest_starts", "quest_event", "count", None, dimension="quest_id"),
    )
    engine = GovernedQueryEngine(store, CATALOG, metrics, InMemoryQueryAudit(), clock=lambda: NOW)
    app = FastAPI()
    app.include_router(create_analytics_router(engine, metrics, trusted, environment="development"))
    failing = FastAPI()
    failing.include_router(
        create_analytics_router(engine, metrics, untrusted, environment="development")
    )
    client = TestClient(app)
    client.state = {"failing": TestClient(failing)}  # type: ignore[assignment]
    return client, metrics


def test_query_contract_returns_pruned_suppressed_cohorts() -> None:
    client, _ = build_client()
    response = client.post(
        "/api/v1/studios/studio-1/games/game_1/analytics/query",
        json={
            "metric": "quest_starts",
            "start_hour": NOW.replace(hour=20).isoformat(),
            "end_hour": NOW.replace(hour=21).isoformat(),
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["metric"] == "quest_starts"
    assert len(body["partitions_scanned"]) == 1
    assert body["cohorts"][0]["dimension_value"] == "quest_intro"
    assert body["cohorts"][0]["cohort_size"] == 30
    assert body["cohorts"][0]["suppressed"] is False
    assert body["cohorts"][0]["value"] == 30.0
    assert len(body["query_digest"]) == 64


def test_metric_registration_contract() -> None:
    client, metrics = build_client()
    listed = client.get("/api/v1/studios/studio-1/games/game_1/analytics/metrics")
    assert listed.status_code == 200
    assert listed.json()["metrics"][0]["name"] == "quest_starts"
    created = client.post(
        "/api/v1/studios/studio-1/games/game_1/analytics/metrics",
        json={
            "name": "session_count",
            "analytics_event": "session_start",
            "aggregation": "count",
        },
    )
    assert created.status_code == 201
    assert metrics.metric("studio-1", "session_count") is not None
    invalid = client.post(
        "/api/v1/studios/studio-1/games/game_1/analytics/metrics",
        json={
            "name": "bad_sum",
            "analytics_event": "session_start",
            "aggregation": "sum",
        },
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "metric_field_required"


def test_export_contract_is_audited_and_scoped() -> None:
    client, _ = build_client()
    exported = client.post(
        "/api/v1/studios/studio-1/games/game_1/analytics/export",
        json={
            "metric": "quest_starts",
            "start_hour": NOW.replace(hour=20).isoformat(),
            "end_hour": NOW.replace(hour=21).isoformat(),
        },
    )
    assert exported.status_code == 202
    body = exported.json()
    assert body["object_keys"][0].startswith("development/game_1/2026-12-21/20/")
    assert len(body["digest"]) == 64
    forbidden = client.post(
        "/api/v1/studios/studio-2/games/game_1/analytics/export",
        json={
            "metric": "quest_starts",
            "start_hour": NOW.replace(hour=20).isoformat(),
            "end_hour": NOW.replace(hour=21).isoformat(),
        },
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"]["code"] == "studio_scope_mismatch"
    unknown = client.post(
        "/api/v1/studios/studio-1/games/game_1/analytics/query",
        json={
            "metric": "unknown",
            "start_hour": NOW.replace(hour=20).isoformat(),
            "end_hour": NOW.replace(hour=21).isoformat(),
        },
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "metric_not_registered"


def test_authentication_contract_fails_closed() -> None:
    client, _ = build_client()
    failing: TestClient = client.state["failing"]  # type: ignore[index]
    response = failing.get("/api/v1/studios/studio-1/games/game_1/analytics/metrics")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "authentication_required"
