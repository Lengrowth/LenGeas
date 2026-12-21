"""Phase 11 determinism: repeated digests for simulation, corpus, experiments, gates."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from packages.domain.balance_assertions import BalanceTarget, evaluate_assertions
from packages.domain.experiments import Experiment, ExperimentService, SecretStore, Variant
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
from packages.simulation import SimulationRunner
from packages.simulation.corpus import build_corpus_report

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


def spec() -> SimulationSpec:
    return SimulationSpec(
        engine_digest="a" * 64,
        schema_digest="b" * 64,
        definition_digest="c" * 64,
        module_digests={"idle": "d" * 64},
        save_schema_version=1,
        strategy_version="2026-12",
        profiles=default_profile_catalog(),
        cohort_size=1,
        seeds=(0x9E3779B97F4A7C15,),
        simulated_hours=24,
        schedule=SessionSchedule(active_hours=(0,), days=1),
        network=NetworkBehavior(),
        payment=PaymentBehavior(),
        ad=AdBehavior(),
        metrics=REQUIRED_METRICS,
        budget=SimulationBudget(),
    )


def test_determinism_repeated_simulations_match_digests_and_artifacts() -> None:
    pinned = spec()
    first = SimulationRunner().run(pinned, studio_id="studio-1", game_id="game_1")
    second = SimulationRunner().run(pinned, studio_id="studio-1", game_id="game_1")
    assert first.result_digest == second.result_digest
    assert first.aggregate == second.aggregate
    assert first.sampled_trace == second.sampled_trace
    assert first.environment == second.environment
    assert {kind: artifact["digest"] for kind, artifact in first.artifacts.items()} == {
        kind: artifact["digest"] for kind, artifact in second.artifacts.items()
    }


def test_determinism_corpus_and_release_report_digests_are_stable() -> None:
    first_corpus = build_corpus_report(clock=lambda: NOW)
    second_corpus = build_corpus_report(clock=lambda: NOW)
    assert first_corpus.report_digest == second_corpus.report_digest
    result = SimulationRunner().run(spec(), studio_id="studio-1", game_id="game_1")
    assertions = evaluate_assertions(
        (BalanceTarget("sessions", "session_count", min_value=1),),
        result.aggregate,
    )
    evidence = ReleaseEvidence(
        "studio-1",
        "game_1",
        SimulationEvidence(
            result.spec_digest,
            result.result_digest,
            True,
            {kind: "c" * 64 for kind in ARTIFACT_KINDS},
            tuple(profile.kind for profile in default_profile_catalog()),
            REQUIRED_METRICS,
            "1",
            "5",
        ),
        assertions,
        ExperimentCompatibilityReport(),
        MonetizationSafetyReport(True, True, True, True),
        DataQualityEvidence(True),
    )
    gate = ReleaseGateService(clock=lambda: NOW)
    assert gate.evaluate(evidence).report_digest == gate.evaluate(evidence).report_digest


def test_determinism_experiment_assignment_matches_across_service_instances() -> None:
    def run() -> tuple[str, int, str]:
        secrets = SecretStore()
        secrets.add_version(1, b"determinism-secret-material")
        service = ExperimentService(secrets, clock=lambda: NOW)
        experiment = service.create(
            Experiment(
                experiment_id="exp_det",
                hypothesis="hypothesis",
                owner="owner-1",
                studio_id="studio-1",
                game_id="game_1",
                eligible_population={"segment": "all"},
                layer="det",
                variants=(Variant("control", 50), Variant("treatment", 50)),
                metrics=("conversion",),
                guardrails=(),
                start_at=NOW - timedelta(hours=1),
                end_at=NOW + timedelta(days=1),
                minimum_sample=1,
                analysis_plan={"primary_metric": "conversion"},
                decision_rule={"direction": "increase"},
            )
        )
        service.start(experiment.experiment_id, actor="owner-1")
        assignment = service.assign(experiment.experiment_id, "player-deterministic")
        assert assignment is not None
        return assignment.variant, assignment.bucket, assignment.secret_version

    assert run() == run()
