"""Contract tests for the Phase 11 experiment API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.experiments_api import create_experiments_router
from packages.domain.experiments import ExperimentService, SecretStore

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


class Principal:
    def __init__(self, actor_id: str = "owner-1", kind: str = "account") -> None:
        self.actor_id = actor_id
        self.studio_id = "studio-1"

        class Kind:
            value = kind

        self.kind = Kind()


async def trusted() -> tuple[Any, Any]:
    return Principal(), None


async def trusted_ai() -> tuple[Any, Any]:
    return Principal("agent-1", "ai_agent"), None


async def untrusted() -> tuple[Any, Any]:
    raise RuntimeError("no credentials")


def build_client() -> tuple[TestClient, TestClient, TestClient, ExperimentService]:
    secrets = SecretStore()
    secrets.add_version(1, b"contract-secret-material")
    service = ExperimentService(secrets, clock=lambda: NOW)
    app = FastAPI()
    app.include_router(create_experiments_router(service, trusted))
    ai_app = FastAPI()
    ai_app.include_router(create_experiments_router(service, trusted_ai))
    failing = FastAPI()
    failing.include_router(create_experiments_router(service, untrusted))
    return TestClient(app), TestClient(ai_app), TestClient(failing), service


def experiment_payload() -> dict[str, Any]:
    return {
        "experiment_id": "exp_contract",
        "hypothesis": "localized pricing improves conversion",
        "owner": "owner-1",
        "eligible_population": {"segment": "all"},
        "layer": "pricing_layer",
        "variants": [
            {"name": "control", "weight": 50, "payload": {"price_display": "standard"}},
            {"name": "treatment", "weight": 50, "payload": {"price_display": "localized"}},
        ],
        "metrics": ["conversion"],
        "guardrails": [{"metric": "crash_rate", "comparator": "<=", "threshold": "0.01"}],
        "start_at": (NOW - timedelta(hours=1)).isoformat(),
        "end_at": (NOW + timedelta(days=1)).isoformat(),
        "minimum_sample": 1,
        "analysis_plan": {"primary_metric": "conversion"},
        "decision_rule": {"direction": "increase", "minimum_lift": "0.01"},
        "schema_fields": ["price_display"],
    }


def test_experiment_lifecycle_contract_over_http() -> None:
    client, ai_client, failing, _ = build_client()
    created = client.post(
        "/api/v1/studios/studio-1/games/game_1/experiments", json=experiment_payload()
    )
    assert created.status_code == 201
    assert created.json()["status"] == "draft"
    duplicate = client.post(
        "/api/v1/studios/studio-1/games/game_1/experiments",
        json={**experiment_payload(), "layer": "other_layer"},
    )
    assert duplicate.status_code == 409
    started = client.post("/api/v1/studios/studio-1/games/game_1/experiments/exp_contract/start")
    assert started.status_code == 200
    assert started.json()["status"] == "running"
    assigned = client.post(
        "/api/v1/studios/studio-1/games/game_1/experiments/exp_contract/assign",
        json={"player_id": "player-1", "context": {"country": "DE"}},
    )
    assert assigned.status_code == 200
    body = assigned.json()
    assert body["assigned"] is True
    variant = body["assignment"]["variant"]
    exposed = client.post(
        "/api/v1/studios/studio-1/games/game_1/experiments/exp_contract/expose",
        json={"player_id": "player-1", "observed_variant": variant},
    )
    assert exposed.status_code == 200
    assert exposed.json()["variant"] == variant
    outcome = client.post(
        "/api/v1/studios/studio-1/games/game_1/experiments/exp_contract/outcomes",
        json={"player_id": "player-1", "metric": "conversion", "value": "12"},
    )
    assert outcome.status_code == 201
    analysis = client.get("/api/v1/studios/studio-1/games/game_1/experiments/exp_contract/analysis")
    assert analysis.status_code == 200
    assert analysis.json()["total_exposures"] == 1
    assert len(analysis.json()["digest"]) == 64
    guardrails = client.post(
        "/api/v1/studios/studio-1/games/game_1/experiments/exp_contract/guardrails/evaluate",
        json={"metrics": {"crash_rate": "0.5"}},
    )
    assert guardrails.status_code == 200
    assert guardrails.json()["status"] == "stopped"
    assert len(guardrails.json()["breaches"]) == 1
    closed = client.post("/api/v1/studios/studio-1/games/game_1/experiments/exp_contract/close")
    assert closed.status_code == 200
    # AI agents cannot record the owner's decision.
    denied = ai_client.post(
        "/api/v1/studios/studio-1/games/game_1/experiments/exp_contract/decide",
        json={"decision": {"decision": "ship"}},
    )
    assert denied.status_code == 409
    assert denied.json()["detail"]["code"] == "experiment_decision_requires_owner"
    decided = client.post(
        "/api/v1/studios/studio-1/games/game_1/experiments/exp_contract/decide",
        json={"decision": {"decision": "iterate", "reason": "guardrail breach"}},
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "decided"
    # Studio scope and authentication fail closed.
    cross = client.post("/api/v1/studios/studio-2/games/game_1/experiments/exp_contract/start")
    assert cross.status_code == 403
    unauth = failing.get("/api/v1/studios/studio-1/games/game_1/experiments")
    assert unauth.status_code == 401
