"""Phase 11 simulation service registry and Studio view-model tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.domain.balance_assertions import BalanceTarget
from packages.domain.experiments import Experiment, ExperimentService, SecretStore, Variant
from packages.domain.monetization import AdPlacement, AdService, Offer, OfferService
from packages.domain.release_gate import (
    DataQualityEvidence,
    ExperimentCompatibilityReport,
    MonetizationSafetyReport,
    ReleaseEvidence,
    ReleaseGateService,
    SimulationEvidence,
)
from packages.domain.simulation_spec import (
    ARTIFACT_KINDS,
    REQUIRED_METRICS,
    AdBehavior,
    NetworkBehavior,
    PaymentBehavior,
    SessionSchedule,
    SimulationBudget,
    SimulationSpec,
    default_profile_catalog,
)
from packages.domain.studio_views import (
    assertion_report_view,
    experiment_view,
    kill_switch_view,
    monetization_catalog_view,
    release_gate_view,
    saved_analytics_query_view,
    simulation_run_view,
)
from packages.simulation.service import SimulationService, SimulationServiceError

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


def spec(**overrides: object) -> SimulationSpec:
    defaults: dict[str, object] = {
        "engine_digest": "a" * 64,
        "schema_digest": "b" * 64,
        "definition_digest": "c" * 64,
        "module_digests": {"idle": "d" * 64},
        "save_schema_version": 1,
        "strategy_version": "2026-12",
        "profiles": default_profile_catalog(),
        "cohort_size": 1,
        "seeds": (0x9E3779B97F4A7C15,),
        "simulated_hours": 24,
        "schedule": SessionSchedule(active_hours=(0,), days=1),
        "network": NetworkBehavior(),
        "payment": PaymentBehavior(),
        "ad": AdBehavior(),
        "metrics": REQUIRED_METRICS,
        "budget": SimulationBudget(),
    }
    defaults.update(overrides)
    return SimulationSpec(**defaults)  # type: ignore[arg-type]


def test_positive_simulation_service_registry_assertions_and_cancel() -> None:
    service = SimulationService(clock=lambda: NOW)
    pinned = spec()
    result = service.submit(pinned, studio_id="studio-1", game_id="game_1")
    assert result.status == "completed"
    assert service.result(pinned.digest) == result
    assert service.result_by_digest(result.result_digest) == result
    status = service.status(pinned.digest)
    assert status["result_digest"] == result.result_digest
    assert status["completed_samples"] == 11
    assert len(service.runs(studio_id="studio-1", game_id="game_1")) == 1
    assert service.runs(studio_id="studio-2") == ()
    assert service.scope(pinned.digest) == ("studio-1", "game_1")
    passed = service.evaluate_assertions(
        pinned.digest,
        (BalanceTarget("sessions", "session_count", min_value=Decimal(1), max_value=Decimal(10)),),
        baseline_result_digest=result.result_digest,
    )
    assert passed.publication_blocked is False
    failed = service.evaluate_assertions(
        pinned.digest,
        (BalanceTarget("faucet", "resource_faucet", max_value=Decimal(0)),),
    )
    assert failed.publication_blocked is True
    with pytest.raises(SimulationServiceError, match="baseline_result_not_found"):
        service.evaluate_assertions(
            pinned.digest,
            (BalanceTarget("x", "session_count", min_value=1),),
            baseline_result_digest="f" * 64,
        )
    cancelled = service.cancel(pinned.digest, "operator request")
    assert cancelled["status"] == "cancelled"
    assert service.status(pinned.digest)["status"] == "cancelled"
    with pytest.raises(SimulationServiceError, match="simulation_run_not_found"):
        service.result("f" * 64)
    with pytest.raises(SimulationServiceError, match="simulation_cancel_reason_required"):
        service.cancel(pinned.digest, "")
    # A fresh service rejects submission of a cancelled specification.
    other = SimulationService(clock=lambda: NOW)
    other.cancel(pinned.digest, "cancelled")
    with pytest.raises(SimulationServiceError, match="simulation_cancelled"):
        other.submit(pinned, studio_id="studio-1", game_id="game_1")
    scoped = SimulationService(clock=lambda: NOW)
    first = scoped.submit(pinned, studio_id="studio-1", game_id="game_1")
    second = scoped.submit(pinned, studio_id="studio-2", game_id="game_2")
    assert first is not second
    assert second.artifacts["aggregate"]["spec_key"].startswith("studio-2/game_2/")
    assert scoped.runs(studio_id="studio-1") == (first,)
    assert scoped.runs(studio_id="studio-2") == (second,)
    assert scoped.scope(pinned.digest, studio_id="studio-2", game_id="game_2") == (
        "studio-2",
        "game_2",
    )
    with pytest.raises(SimulationServiceError, match="simulation_run_not_found"):
        scoped.result(pinned.digest, studio_id="studio-1", game_id="game_2")


def test_positive_studio_view_models_cover_phase11_surfaces() -> None:
    service = SimulationService(clock=lambda: NOW)
    pinned = spec()
    result = service.submit(pinned, studio_id="studio-1", game_id="game_1")
    run_view = simulation_run_view(result, include_aggregate=True)
    assert run_view["spec_digest"] == pinned.digest
    assert run_view["result_digest"] == result.result_digest
    assert run_view["status"] == "completed"
    assert len(run_view["artifacts"]) == len(ARTIFACT_KINDS)
    assert run_view["artifacts"][0]["digest"]
    assert run_view["cost_usd"] is not None
    assert run_view["cached"] is False
    assert run_view["aggregate"]["sample_count"] == 11
    assert run_view["sampled_trace"]
    report = service.evaluate_assertions(
        pinned.digest,
        (BalanceTarget("sessions", "session_count", min_value=1),),
    )
    assertion_view = assertion_report_view(report)
    assert assertion_view["publication_blocked"] is False
    assert assertion_view["results"][0]["status"] == "pass"

    secrets = SecretStore()
    secrets.add_version(1, b"view-secret-material-1234")
    experiments = ExperimentService(secrets, clock=lambda: NOW)
    experiment = experiments.create(
        Experiment(
            experiment_id="exp_view",
            hypothesis="hypothesis",
            owner="owner-1",
            studio_id="studio-1",
            game_id="game_1",
            eligible_population={"segment": "all"},
            layer="pricing",
            variants=(Variant("control", 50), Variant("treatment", 50)),
            metrics=("conversion",),
            guardrails=(),
            start_at=NOW,
            end_at=NOW + timedelta(days=1),
            minimum_sample=1,
            analysis_plan={"primary_metric": "conversion"},
            decision_rule={"direction": "increase"},
        )
    )
    exp_view = experiment_view(experiment, analysis=experiments.analysis("exp_view"))
    assert exp_view["allowed_transitions"] == ["start"]
    assert exp_view["analysis"]["total_exposures"] == 0

    ads = AdService(clock=lambda: NOW)
    placement = ads.create_placement(AdPlacement("rewarded_shop", "game_1", "rewarded", "coins_50"))
    offers = OfferService(clock=lambda: NOW)
    offer = offers.create(
        Offer(
            offer_id="starter",
            game_id="game_1",
            name="Starter",
            product_ids=("coins_pack",),
            base_price_amount=499,
            currency="USD",
            start_at=NOW,
            end_at=NOW + timedelta(days=1),
        )
    )
    catalog_view = monetization_catalog_view([], [placement], [offer])
    assert catalog_view["ad_placements"][0]["kill_switch_action"] == "kill"
    assert catalog_view["offers"][0]["kill_switch_action"] == "kill"
    assert catalog_view["bounds"]["currency_pattern"] == "^[A-Z]{3}$"
    switch = kill_switch_view(
        kind="ad_placement",
        object_id="rewarded_shop",
        killed=True,
        actor="owner-1",
        reason="incident",
    )
    assert switch["killed"] is True
    assert (
        saved_analytics_query_view(
            [{"name": "starts", "analytics_event": "quest_event", "aggregation": "count"}]
        )["queries"][0]["name"]
        == "starts"
    )

    gate_report = ReleaseGateService(clock=lambda: NOW).evaluate(
        ReleaseEvidence(
            "studio-1",
            "game_1",
            SimulationEvidence(
                pinned.digest,
                result.result_digest,
                True,
                {kind: "c" * 64 for kind in ARTIFACT_KINDS},
                tuple(default_profile_catalog()[i].kind for i in range(11)),
                REQUIRED_METRICS,
                "0",
                "5",
            ),
            report,
            ExperimentCompatibilityReport(),
            MonetizationSafetyReport(True, True, True, True),
            DataQualityEvidence(True),
        )
    )
    gate_view = release_gate_view(gate_report)
    assert gate_view["passed"] is True
    assert gate_view["blocker_categories"] == []
