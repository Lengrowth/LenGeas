"""Contract tests for the Phase 11 simulation, assertions, and release-gate API."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.simulation_api import create_simulation_router
from packages.domain.release_gate import ReleaseGateService
from packages.domain.simulation_spec import ARTIFACT_KINDS, REQUIRED_METRICS
from packages.simulation.service import SimulationService


class Principal:
    actor_id = "owner-1"
    studio_id = "studio-1"

    class Kind:
        value = "account"

    kind = Kind()


async def trusted() -> tuple[Any, Any]:
    return Principal(), None


async def untrusted() -> tuple[Any, Any]:
    raise RuntimeError("no credentials")


def build_client() -> tuple[TestClient, TestClient, SimulationService]:
    service = SimulationService()
    gate = ReleaseGateService()
    app = FastAPI()
    app.include_router(create_simulation_router(service, gate, trusted))
    failing = FastAPI()
    failing.include_router(create_simulation_router(service, gate, untrusted))
    return TestClient(app), TestClient(failing), service


def run_body() -> dict[str, Any]:
    return {
        "engine_digest": "a" * 64,
        "schema_digest": "b" * 64,
        "definition_digest": "c" * 64,
        "module_digests": {"idle": "d" * 64},
        "strategy_version": "2026-12",
        "cohort_size": 1,
        "seeds": [1],
        "simulated_hours": 24,
        "schedule": {"active_hours": [0], "days": 1},
        "metrics": list(REQUIRED_METRICS),
        "artifacts": list(ARTIFACT_KINDS),
    }


def test_simulation_run_assertions_and_release_gate_contract() -> None:
    client, failing, _ = build_client()
    created = client.post("/api/v1/studios/studio-1/games/game_1/simulations/runs", json=run_body())
    assert created.status_code == 201
    run = created.json()
    assert run["status"] == "completed"
    assert run["completed_samples"] == 11
    assert len(run["artifacts"]) == len(ARTIFACT_KINDS)
    spec_digest = run["spec_digest"]
    result_digest = run["result_digest"]
    read = client.get(f"/api/v1/studios/studio-1/games/game_1/simulations/runs/{spec_digest}")
    assert read.status_code == 200
    assert read.json()["result_digest"] == result_digest
    listed = client.get("/api/v1/studios/studio-1/games/game_1/simulations/runs")
    assert listed.status_code == 200
    assert listed.json()["runs"][0]["spec_digest"] == spec_digest
    result = client.get(
        f"/api/v1/studios/studio-1/games/game_1/simulations/runs/{spec_digest}/result"
    )
    assert result.status_code == 200
    assert result.json()["aggregate"]["sample_count"] == 11
    assertions = client.post(
        f"/api/v1/studios/studio-1/games/game_1/simulations/runs/{spec_digest}/assertions",
        json={
            "targets": [
                {
                    "assertion_id": "sessions",
                    "metric": "session_count",
                    "min_value": "1",
                    "max_value": "10",
                }
            ],
            "baseline_result_digest": result_digest,
        },
    )
    assert assertions.status_code == 200
    assert assertions.json()["publication_blocked"] is False
    artifact_digests = {item["kind"]: item["digest"] for item in run["artifacts"]}
    release_body = {
        "simulation": {
            "spec_digest": spec_digest,
            "result_digest": result_digest,
            "repeated_digests_match": True,
            "artifact_digests": artifact_digests,
            "profiles": [
                "casual",
                "regular",
                "heavy",
                "no_spend",
                "rewarded_ad",
                "purchaser",
                "completionist",
                "optimizer",
                "churn_risk",
                "offline_heavy",
                "adversarial",
            ],
            "metrics": list(REQUIRED_METRICS),
            "cost_usd": "0",
            "cost_budget_usd": "5",
        },
        "targets": [{"assertion_id": "sessions", "metric": "session_count", "min_value": "1"}],
        "experiment_compatibility": {},
        "monetization_safety": {
            "ads_policy_passed": True,
            "offers_policy_passed": True,
            "kill_switches_ready": True,
            "purchase_reconciliation_ok": True,
        },
        "data_quality": {"valid": True},
    }
    passed = client.post(
        "/api/v1/studios/studio-1/games/game_1/release-gate/evaluate",
        json=release_body,
    )
    assert passed.status_code == 200
    assert passed.json()["passed"] is True
    blocked_body = {
        **release_body,
        "simulation": {**release_body["simulation"], "repeated_digests_match": False},
    }
    blocked = client.post(
        "/api/v1/studios/studio-1/games/game_1/release-gate/evaluate",
        json=blocked_body,
    )
    assert blocked.status_code == 200
    assert blocked.json()["passed"] is False
    assert blocked.json()["blockers"][0]["code"] == "simulation_digests_mismatch"
    cross = client.get(f"/api/v1/studios/studio-2/games/game_1/simulations/runs/{spec_digest}")
    assert cross.status_code == 403
    other_game = client.get(f"/api/v1/studios/studio-1/games/game_2/simulations/runs/{spec_digest}")
    assert other_game.status_code == 404
    unauth = failing.get("/api/v1/studios/studio-1/games/game_1/simulations/runs")
    assert unauth.status_code == 401
    bad_spec = client.post(
        "/api/v1/studios/studio-1/games/game_1/simulations/runs",
        json={**run_body(), "engine_digest": "short"},
    )
    assert bad_spec.status_code == 422
    cancelled = client.post(
        f"/api/v1/studios/studio-1/games/game_1/simulations/runs/{spec_digest}/cancel",
        json={"reason": "operator request"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
