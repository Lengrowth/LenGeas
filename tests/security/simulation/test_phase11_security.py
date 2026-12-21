"""Security: Phase 11 tenant scope, owner decisions, consent, idempotency, and gate."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.experiments_api import create_experiments_router
from apps.api.app.monetization_api import create_monetization_router
from apps.api.app.simulation_api import create_simulation_router
from packages.domain.balance_assertions import BalanceTarget, evaluate_assertions
from packages.domain.economy import InMemoryEconomyLedger
from packages.domain.entitlements import InMemoryEntitlementRepository, VerifiedPurchase
from packages.domain.experiments import (
    Experiment,
    ExperimentError,
    ExperimentService,
    Guardrail,
    SecretStore,
    Variant,
)
from packages.domain.monetization import (
    AdConsent,
    AdError,
    AdPlacement,
    AdService,
    InMemoryStoreVerifier,
    Offer,
    OfferError,
    OfferService,
    Product,
    ProductCatalog,
    PurchaseError,
    PurchaseService,
)
from packages.domain.providers.store_receipts import ProviderWebhook
from packages.domain.release_gate import (
    ReleaseEvidence,
    ReleaseGateError,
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
from packages.simulation.service import SimulationService

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


class Principal:
    def __init__(
        self, studio_id: str = "studio-1", actor_id: str = "owner-1", kind: str = "account"
    ) -> None:
        self.studio_id = studio_id
        self.actor_id = actor_id

        class Kind:
            value = kind

        self.kind = Kind()


def make_trusted(principal: Principal) -> Any:
    async def trusted() -> tuple[Any, Any]:
        return principal, None

    return trusted


async def untrusted() -> tuple[Any, Any]:
    raise RuntimeError("no credentials")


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
        seeds=(1,),
        simulated_hours=24,
        schedule=SessionSchedule(active_hours=(0,), days=1),
        network=NetworkBehavior(),
        payment=PaymentBehavior(),
        ad=AdBehavior(),
        metrics=REQUIRED_METRICS,
        budget=SimulationBudget(),
    )


def test_security_simulation_api_tenant_scope_and_fail_closed_auth() -> None:
    service = SimulationService(clock=lambda: NOW)
    gate = ReleaseGateService(clock=lambda: NOW)
    app = FastAPI()
    app.include_router(create_simulation_router(service, gate, make_trusted(Principal())))
    failing = FastAPI()
    failing.include_router(create_simulation_router(service, gate, untrusted))
    client = TestClient(app)
    body = {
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
    created = client.post("/api/v1/studios/studio-1/games/game_1/simulations/runs", json=body)
    assert created.status_code == 201
    spec_digest = created.json()["spec_digest"]
    cross = client.get(f"/api/v1/studios/studio-2/games/game_1/simulations/runs/{spec_digest}")
    assert cross.status_code == 403
    assert cross.json()["detail"]["code"] == "studio_scope_mismatch"
    other_game = client.get(f"/api/v1/studios/studio-1/games/game_2/simulations/runs/{spec_digest}")
    assert other_game.status_code == 404
    assert (
        TestClient(failing)
        .get("/api/v1/studios/studio-1/games/game_1/simulations/runs")
        .status_code
        == 401
    )


def test_security_experiment_agent_cannot_decide_and_layers_are_exclusive() -> None:
    secrets = SecretStore()
    secrets.add_version(1, b"security-secret-material")
    service = ExperimentService(secrets, clock=lambda: NOW)
    experiment = service.create(
        Experiment(
            experiment_id="exp_secure",
            hypothesis="hypothesis",
            owner="owner-1",
            studio_id="studio-1",
            game_id="game_1",
            eligible_population={"player_ids": ["player-1"]},
            layer="secure_layer",
            variants=(Variant("control", 50), Variant("treatment", 50)),
            metrics=("conversion",),
            guardrails=(Guardrail("crash_rate", "<=", Decimal("0.01")),),
            start_at=NOW - timedelta(hours=1),
            end_at=NOW + timedelta(days=1),
            minimum_sample=1,
            analysis_plan={"primary_metric": "conversion"},
            decision_rule={"direction": "increase"},
        )
    )
    service.start(experiment.experiment_id, actor="owner-1")
    assert service.assign(experiment.experiment_id, "player-2") is None
    assignment = service.assign(experiment.experiment_id, "player-1")
    assert assignment is not None
    with pytest.raises(ExperimentError, match="experiment_assignment_required"):
        service.record_exposure(experiment.experiment_id, "player-2")
    with pytest.raises(ExperimentError, match="experiment_decision_requires_owner"):
        service.decide(experiment.experiment_id, "ship", actor=Principal(kind="ai_agent"))
    with pytest.raises(ExperimentError, match="experiment_layer_conflict"):
        service.create(
            Experiment(
                experiment_id="exp_other",
                hypothesis="hypothesis",
                owner="owner-1",
                studio_id="studio-1",
                game_id="game_1",
                eligible_population={"segment": "all"},
                layer="secure_layer",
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
    api_app = FastAPI()
    api_app.include_router(
        create_experiments_router(service, make_trusted(Principal(kind="ai_agent")))
    )
    denied = TestClient(api_app).post(
        "/api/v1/studios/studio-1/games/game_1/experiments/exp_secure/decide",
        json={"decision": "ship"},
    )
    assert denied.status_code == 409
    assert denied.json()["detail"]["code"] == "experiment_decision_requires_owner"


def test_security_ads_consent_offers_targeting_and_kill_switches() -> None:
    ads = AdService(clock=lambda: NOW)
    ads.create_placement(AdPlacement("rewarded_shop", "game_1", "rewarded", "coins_50"))
    with pytest.raises(AdError, match="ad_placement_not_found"):
        ads.request(
            "missing",
            "player-1",
            consent=AdConsent("player-1", ad_consent=True),
            session_id="s",
        )
    denied = ads.request(
        "rewarded_shop",
        "player-1",
        consent=AdConsent("player-1", ad_consent=False),
        session_id="s",
    )
    assert denied.eligible is False and denied.reason == "consent_required"
    cross_player = ads.request(
        "rewarded_shop",
        "player-1",
        consent=AdConsent("player-2", ad_consent=True),
        session_id="s",
    )
    assert cross_player.eligible is False and cross_player.reason == "consent_required"
    offers = OfferService(clock=lambda: NOW)
    offers.create(
        Offer(
            offer_id="offer_secure",
            game_id="game_1",
            name="Secure Offer",
            product_ids=("coins_pack",),
            base_price_amount=499,
            currency="USD",
            start_at=NOW - timedelta(hours=1),
            end_at=NOW + timedelta(days=1),
            price_localization={"DE": {"amount": 499, "currency": "EUR"}},
            targeting={"countries": ["DE"], "segments": ["new_player"]},
        )
    )
    assert (
        offers.eligible_offers(
            "game_1",
            "player-1",
            context={"country": "US", "segments": ["new_player"]},
        )
        == ()
    )
    assert (
        offers.eligible_offers(
            "game_1",
            "player-1",
            context={"country": "DE", "segments": ["other"]},
        )
        == ()
    )
    killed = offers.kill_switch("offer_secure", actor="owner-1", reason="incident")
    assert killed.killed is True
    with pytest.raises(OfferError, match="offer_not_eligible"):
        offers.expose(
            "offer_secure",
            "player-1",
            context={"country": "DE", "segments": ["new_player"]},
        )
    analytics = [*ads.analytics_events(), *offers.analytics_events()]
    assert all("revenue" not in str(item).lower() for item in analytics)
    assert all("email" not in str(item).lower() for item in analytics)


def test_security_purchase_conflict_double_refund_and_webhook_replay() -> None:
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
    entitlements = InMemoryEntitlementRepository()
    ledger = InMemoryEconomyLedger()
    verifier = InMemoryStoreVerifier()
    service = PurchaseService(products, entitlements, ledger, verifier=verifier, clock=lambda: NOW)
    verifier.register(
        VerifiedPurchase(
            "apple",
            "txn-secure",
            "apple_coins_pack",
            "player-1",
            "game_1",
            "studio-1",
            NOW,
            None,
            "sandbox",
        )
    )
    pending = service.pending_purchase(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        product_id="coins_pack",
        provider="apple",
        idempotency_key="secure-idem",
    )
    completed = service.complete(pending.purchase_id, transaction_id="txn-secure")
    with pytest.raises(PurchaseError, match="provider_transaction_conflict"):
        service.process_verified(
            VerifiedPurchase(
                "apple",
                "txn-secure",
                "apple_coins_pack",
                "player-2",
                "game_1",
                "studio-1",
                NOW,
                None,
                "sandbox",
            ),
            idempotency_key="other-idem",
        )
    service.refund(
        "apple",
        "txn-secure",
        reason="refund",
        actor="owner-1",
        support_case_id="case-1",
    )
    service.refund(
        "apple",
        "txn-secure",
        reason="duplicate refund",
        actor="owner-1",
        support_case_id="case-1",
    )
    assert ledger.balance("player:player-1:coins", "coins") == 0
    assert len(ledger.transactions()) == 2
    webhook = ProviderWebhook("apple", "event-sec", "txn-secure", "REFUND", "digest-sec", NOW)
    assert service.apply_webhook(webhook, outcome="refund") is True
    assert service.apply_webhook(webhook, outcome="refund") is False
    with pytest.raises(PurchaseError, match="webhook_replay_conflict"):
        service.apply_webhook(
            ProviderWebhook("apple", "event-sec", "txn-secure", "REFUND", "different", NOW),
            outcome="refund",
        )
    with pytest.raises(PurchaseError, match="support_case_required"):
        service.support_view("player-1", support_case_id="", actor="support")
    assert completed.status == "completed"
    del entitlements


def test_security_monetization_api_scope_and_required_idempotency() -> None:
    ads = AdService(clock=lambda: NOW)
    offers = OfferService(clock=lambda: NOW)
    catalog = ProductCatalog()
    purchases = PurchaseService(
        catalog, InMemoryEntitlementRepository(), InMemoryEconomyLedger(), clock=lambda: NOW
    )
    app = FastAPI()
    app.include_router(
        create_monetization_router(ads, offers, purchases, catalog, make_trusted(Principal()))
    )
    client = TestClient(app)
    product = client.post(
        "/api/v1/studios/studio-1/games/game_1/monetization/products",
        json={
            "product_id": "coins_pack",
            "name": "Coins Pack",
            "kind": "consumable",
            "price_amount": 499,
            "currency": "USD",
            "grant_asset": "coins",
            "grant_amount": 100,
        },
    )
    assert product.status_code == 201
    missing_key = client.post(
        "/api/v1/games/game_1/players/player-1/purchases",
        json={"product_id": "coins_pack", "provider": "apple"},
    )
    assert missing_key.status_code == 422
    cross = client.get("/api/v1/studios/studio-2/games/game_1/monetization/products")
    assert cross.status_code == 403


def test_security_release_gate_fails_closed_without_evidence() -> None:
    service = ReleaseGateService(clock=lambda: NOW)
    simulation = SimulationEvidence(
        "a" * 64,
        "b" * 64,
        True,
        {kind: "c" * 64 for kind in ARTIFACT_KINDS},
        tuple(profile.kind for profile in default_profile_catalog()),
        REQUIRED_METRICS,
        "1",
        "5",
    )
    report = service.evaluate(
        ReleaseEvidence(
            "studio-1",
            "game_1",
            simulation,
            None,
            None,
            None,
            None,
        )
    )
    assert report.passed is False
    codes = {blocker.code for blocker in report.blockers}
    assert {
        "balance_evidence_missing",
        "experiment_compatibility_missing",
        "monetization_safety_missing",
        "data_quality_missing",
    } <= codes
    aggregate = {
        "sample_count": 1,
        "overall": {
            "sample_count": 1,
            "session_count": {
                "count": 1,
                "mean": "2",
                "stddev": "0",
                "p50": "2",
                "p90": "2",
                "p95": "2",
                "p99": "2",
                "min": "2",
                "max": "2",
                "sum": "2",
            },
        },
        "cohorts": {},
    }
    blocked = evaluate_assertions(
        (BalanceTarget("sessions", "session_count", min_value=1),), aggregate
    )
    assert blocked.publication_blocked is False
    with pytest.raises(ReleaseGateError):
        SimulationEvidence("bad", "b" * 64, True, {}, (), (), "1", "5")
