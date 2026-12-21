"""Bounded-performance tests for Phase 11 simulation, corpus, experiments, and purchases."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from packages.domain.balance_assertions import BalanceTarget, evaluate_assertions
from packages.domain.economy import InMemoryEconomyLedger
from packages.domain.entitlements import InMemoryEntitlementRepository
from packages.domain.experiments import (
    Experiment,
    ExperimentService,
    SecretStore,
    Variant,
)
from packages.domain.monetization import (
    InMemoryStoreVerifier,
    Product,
    ProductCatalog,
    PurchaseService,
)
from packages.domain.simulation_spec import (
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


def spec(cohort_size: int = 2) -> SimulationSpec:
    return SimulationSpec(
        engine_digest="a" * 64,
        schema_digest="b" * 64,
        definition_digest="c" * 64,
        module_digests={"idle": "d" * 64},
        save_schema_version=1,
        strategy_version="2026-12",
        profiles=default_profile_catalog(),
        cohort_size=cohort_size,
        seeds=(0x9E3779B97F4A7C15,),
        simulated_hours=24,
        schedule=SessionSchedule(active_hours=(0,), days=1),
        network=NetworkBehavior(),
        payment=PaymentBehavior(),
        ad=AdBehavior(),
        metrics=REQUIRED_METRICS,
        budget=SimulationBudget(),
    )


def test_bounded_performance_simulation_run_and_assertions() -> None:
    started = time.perf_counter()
    result = SimulationRunner().run(spec(cohort_size=2), studio_id="studio-1", game_id="game_1")
    elapsed = time.perf_counter() - started
    assert result.completed_samples == 22
    assert elapsed < 5.0
    targets = tuple(
        BalanceTarget(
            f"assertion_{index}",
            "session_count",
            min_value=Decimal(1),
            max_value=Decimal(10),
        )
        for index in range(100)
    )
    started = time.perf_counter()
    report = evaluate_assertions(targets, result.aggregate)
    assert report.publication_blocked is False
    assert time.perf_counter() - started < 1.0


def test_bounded_performance_corpus_report_generation() -> None:
    started = time.perf_counter()
    report = build_corpus_report()
    elapsed = time.perf_counter() - started
    assert report.defects_caught is True
    assert elapsed < 20.0


def test_bounded_performance_experiment_assignment_and_analysis() -> None:
    secrets = SecretStore()
    secrets.add_version(1, b"performance-secret-material")
    service = ExperimentService(secrets, clock=lambda: NOW)
    experiment = service.create(
        Experiment(
            experiment_id="exp_perf",
            hypothesis="hypothesis",
            owner="owner-1",
            studio_id="studio-1",
            game_id="game_1",
            eligible_population={"segment": "all"},
            layer="perf",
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
    started = time.perf_counter()
    for index in range(500):
        player = f"player-{index}"
        assignment = service.assign(experiment.experiment_id, player)
        assert assignment is not None
        service.record_exposure(
            experiment.experiment_id, player, observed_variant=assignment.variant
        )
        service.record_outcome(experiment.experiment_id, player, "conversion", index % 5)
    analysis = service.analysis(experiment.experiment_id)
    elapsed = time.perf_counter() - started
    assert analysis["total_exposures"] == 500
    assert elapsed < 5.0


def test_bounded_performance_purchase_and_reconciliation() -> None:
    products = ProductCatalog()
    products.register(
        Product(
            "coins_pack",
            "game_1",
            "Coins Pack",
            "consumable",
            499,
            "USD",
            grant_asset="coins",
            grant_amount=100,
        )
    )
    ledger = InMemoryEconomyLedger()
    service = PurchaseService(
        products,
        InMemoryEntitlementRepository(),
        ledger,
        verifier=InMemoryStoreVerifier(),
        clock=lambda: NOW,
    )
    started = time.perf_counter()
    for index in range(100):
        from packages.domain.entitlements import VerifiedPurchase

        service.process_verified(
            VerifiedPurchase(
                "apple",
                f"txn-{index}",
                "coins_pack",
                f"player-{index}",
                "game_1",
                "studio-1",
                NOW,
                None,
                "sandbox",
            ),
            idempotency_key=f"idem-{index}",
        )
    report = service.reconcile()
    elapsed = time.perf_counter() - started
    assert report.ok is True
    assert len(ledger.transactions()) == 100
    assert elapsed < 5.0
