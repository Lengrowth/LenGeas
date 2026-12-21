"""Phase 11 integration: checkpoint recovery, corpus CLI, and release evidence chain."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from packages.domain.balance_assertions import BalanceTarget
from packages.domain.economy import InMemoryEconomyLedger
from packages.domain.entitlements import InMemoryEntitlementRepository, VerifiedPurchase
from packages.domain.experiments import Experiment, ExperimentService, SecretStore, Variant
from packages.domain.monetization import (
    AdPlacement,
    AdService,
    InMemoryStoreVerifier,
    Offer,
    OfferService,
    Product,
    ProductCatalog,
    PurchaseService,
)
from packages.domain.release_gate import (
    DataQualityEvidence,
    ReleaseEvidence,
    ReleaseGateService,
    SimulationEvidence,
    experiment_compatibility_from_service,
    monetization_safety_from_services,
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
from packages.persistence.r2.artifacts import InMemoryArtifactStore, digest_bytes
from packages.simulation import (
    InMemorySimulationCheckpointStore,
    SimulationInterrupted,
    SimulationRunner,
)
from packages.simulation.service import SimulationService

ROOT = Path(__file__).resolve().parents[3]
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


def test_integration_checkpoint_recovery_and_artifact_store() -> None:
    pinned = spec()
    artifacts = InMemoryArtifactStore()
    checkpoints = InMemorySimulationCheckpointStore()
    baseline = SimulationRunner().run(
        pinned, studio_id="studio-1", game_id="game_1", artifact_store=artifacts
    )
    try:
        SimulationRunner().run(
            pinned,
            studio_id="studio-1",
            game_id="game_1",
            checkpoint_store=checkpoints,
            artifact_store=artifacts,
            should_stop=lambda completed: completed >= 4,
        )
    except SimulationInterrupted:
        pass
    resumed = SimulationRunner().run(
        pinned,
        studio_id="studio-1",
        game_id="game_1",
        checkpoint_store=checkpoints,
        artifact_store=artifacts,
    )
    assert resumed.result_digest == baseline.result_digest
    checkpoint = checkpoints.load(pinned.digest)
    assert checkpoint is not None and checkpoint.completed == 11
    for kind, artifact in resumed.artifacts.items():
        payload = artifacts.get(
            studio_id="studio-1",
            game_id="game_1",
            artifact_type=kind,
            digest=artifact["digest"],
        )
        assert digest_bytes(payload) == artifact["digest"]


def test_integration_corpus_cli_generates_and_verifies_signed_report() -> None:
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "corpus-report.json"
        generated = subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "dev" / "phase11_corpus.py"),
                "generate",
                "--output",
                str(output),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert generated.returncode == 0, generated.stderr
        verified = subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "dev" / "phase11_corpus.py"),
                "verify",
                "--input",
                str(output),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert verified.returncode == 0, verified.stderr
        document = json.loads(output.read_text(encoding="utf-8"))
        assert document["signed"] is True
        assert document["defects_caught"] is True


def test_integration_full_phase11_evidence_chain_reaches_release_gate() -> None:
    pinned = spec()
    service = SimulationService(clock=lambda: NOW)
    result = service.submit(pinned, studio_id="studio-1", game_id="game_1")
    assertions = service.evaluate_assertions(
        pinned.digest,
        (
            BalanceTarget("sessions", "session_count", min_value=Decimal(1)),
            BalanceTarget("faucet", "resource_faucet", min_value=Decimal(1)),
        ),
    )
    secrets = SecretStore()
    secrets.add_version(1, b"integration-secret-material")
    experiments = ExperimentService(secrets, clock=lambda: NOW)
    experiment = experiments.create(
        Experiment(
            experiment_id="exp_integration",
            hypothesis="hypothesis",
            owner="owner-1",
            studio_id="studio-1",
            game_id="game_1",
            eligible_population={"segment": "all"},
            layer="pricing",
            variants=(
                Variant("control", 50, {"price_display": "standard"}),
                Variant("treatment", 50, {"price_display": "localized"}),
            ),
            metrics=("conversion",),
            guardrails=(),
            start_at=NOW - timedelta(hours=1),
            end_at=NOW + timedelta(days=1),
            minimum_sample=1,
            analysis_plan={"primary_metric": "conversion"},
            decision_rule={"direction": "increase", "minimum_lift": "0.01"},
            schema_fields=("price_display",),
        )
    )
    experiments.start(experiment.experiment_id, actor="owner-1")
    assignment = experiments.assign(experiment.experiment_id, "player-1")
    assert assignment is not None
    experiments.record_exposure(
        experiment.experiment_id,
        "player-1",
        observed_variant=assignment.variant,
    )
    experiments.record_outcome(experiment.experiment_id, "player-1", "conversion", 5)
    compatibility = experiment_compatibility_from_service(
        experiments, "game_1", allowed_schema_fields=("price_display",)
    )
    assert compatibility.ok is True

    products = ProductCatalog()
    products.register(
        Product(
            "coins_pack",
            "game_1",
            "Coins Pack",
            "consumable",
            499,
            "USD",
            {"apple": "apple_coins_pack"},
            grant_asset="coins",
            grant_amount=100,
        )
    )
    ads = AdService(clock=lambda: NOW)
    ads.create_placement(AdPlacement("rewarded_shop", "game_1", "rewarded", "coins_50"))
    offers = OfferService(clock=lambda: NOW)
    offers.create(
        Offer(
            offer_id="starter_pack",
            game_id="game_1",
            name="Starter Pack",
            product_ids=("coins_pack",),
            base_price_amount=499,
            currency="USD",
            start_at=NOW - timedelta(hours=1),
            end_at=NOW + timedelta(days=1),
        )
    )
    verifier = InMemoryStoreVerifier()
    ledger = InMemoryEconomyLedger()
    purchases = PurchaseService(
        products,
        InMemoryEntitlementRepository(),
        ledger,
        verifier=verifier,
        clock=lambda: NOW,
    )
    verifier.register(
        VerifiedPurchase(
            "apple",
            "txn-integration",
            "apple_coins_pack",
            "player-1",
            "game_1",
            "studio-1",
            NOW,
            None,
            "sandbox",
        )
    )
    pending = purchases.pending_purchase(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        product_id="coins_pack",
        provider="apple",
        idempotency_key="integration-idem",
    )
    purchases.complete(pending.purchase_id, transaction_id="txn-integration")
    safety = monetization_safety_from_services(ads, offers, purchases, "game_1")
    assert safety.ok is True
    evidence = ReleaseEvidence(
        "studio-1",
        "game_1",
        SimulationEvidence(
            pinned.digest,
            result.result_digest,
            True,
            {kind: artifact["digest"] for kind, artifact in result.artifacts.items()},
            tuple(profile.kind for profile in pinned.profiles),
            tuple(result.aggregate["metrics"]),
            "0",
            "5",
        ),
        assertions,
        compatibility,
        safety,
        DataQualityEvidence(True),
    )
    report = ReleaseGateService(clock=lambda: NOW).evaluate(evidence)
    assert report.passed is True
    assert report.blockers == ()
    assert set(ARTIFACT_KINDS) <= set(result.artifacts)
