"""Contract tests for the Phase 11 monetization API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.monetization_api import create_monetization_router
from packages.domain.economy import InMemoryEconomyLedger
from packages.domain.entitlements import InMemoryEntitlementRepository, VerifiedPurchase
from packages.domain.monetization import (
    AdService,
    InMemoryStoreVerifier,
    OfferService,
    ProductCatalog,
    PurchaseService,
)

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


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


def build_client() -> tuple[TestClient, TestClient, InMemoryStoreVerifier]:
    ads = AdService(clock=lambda: NOW)
    offers = OfferService(clock=lambda: NOW)
    catalog = ProductCatalog()
    entitlements = InMemoryEntitlementRepository()
    ledger = InMemoryEconomyLedger()
    verifier = InMemoryStoreVerifier()
    purchases = PurchaseService(catalog, entitlements, ledger, verifier=verifier, clock=lambda: NOW)
    app = FastAPI()
    app.include_router(create_monetization_router(ads, offers, purchases, catalog, trusted))
    failing = FastAPI()
    failing.include_router(create_monetization_router(ads, offers, purchases, catalog, untrusted))
    return TestClient(app), TestClient(failing), verifier


def test_monetization_ads_offers_contract() -> None:
    client, failing, _ = build_client()
    placement = client.post(
        "/api/v1/studios/studio-1/games/game_1/monetization/ads/placements",
        json={
            "placement_id": "rewarded_shop",
            "format": "rewarded",
            "reward_id": "coins_50",
            "frequency_cap_per_day": 2,
            "frequency_cap_per_session": 1,
            "min_interval_seconds": 0,
        },
    )
    assert placement.status_code == 201
    denied = client.post(
        "/api/v1/games/game_1/players/player-1/ads/rewarded_shop/request",
        json={"session_id": "s1", "ad_consent": False},
    )
    assert denied.status_code == 200
    assert denied.json()["eligible"] is False
    assert denied.json()["reason"] == "consent_required"
    eligible = client.post(
        "/api/v1/games/game_1/players/player-1/ads/rewarded_shop/request",
        json={"session_id": "s1", "ad_consent": True},
    )
    assert eligible.status_code == 200
    decision_id = eligible.json()["decision_id"]
    completed = client.post(
        f"/api/v1/games/game_1/players/player-1/ads/decisions/{decision_id}/outcome",
        json={"outcome": "completed"},
    )
    assert completed.status_code == 200
    assert completed.json()["reward_granted"] is True
    killed = client.post(
        "/api/v1/studios/studio-1/games/game_1/monetization/ads/placements/rewarded_shop/kill",
        json={"reason": "incident"},
    )
    assert killed.status_code == 200
    assert killed.json()["killed"] is True
    offer = client.post(
        "/api/v1/studios/studio-1/games/game_1/monetization/offers",
        json={
            "offer_id": "starter_pack",
            "name": "Starter Pack",
            "product_ids": ["coins_pack"],
            "base_price_amount": 499,
            "currency": "USD",
            "start_at": (NOW - timedelta(hours=1)).isoformat(),
            "end_at": (NOW + timedelta(days=1)).isoformat(),
            "price_localization": {
                "DE": {"amount": 499, "currency": "EUR"},
                "*": {"amount": 599, "currency": "USD"},
            },
            "targeting": {"countries": ["US", "DE"], "segments": ["new_player"]},
        },
    )
    assert offer.status_code == 201
    listed = client.get(
        "/api/v1/games/game_1/players/player-1/offers",
        params={"country": "DE", "segments": "new_player", "account_age_days": 2},
    )
    assert listed.status_code == 200
    assert listed.json()["offers"][0]["price_amount"] == 499
    assert listed.json()["offers"][0]["currency"] == "EUR"
    exposed = client.post(
        "/api/v1/games/game_1/players/player-1/offers/starter_pack/expose",
        json={"country": "DE", "segments": ["new_player"], "account_age_days": 2},
    )
    assert exposed.status_code == 200
    cross = client.post(
        "/api/v1/studios/studio-2/games/game_1/monetization/ads/placements",
        json={"placement_id": "x", "format": "rewarded", "reward_id": "r"},
    )
    assert cross.status_code == 403
    unauth = failing.get("/api/v1/studios/studio-1/games/game_1/monetization/ads/placements")
    assert unauth.status_code == 401


def test_monetization_purchase_subscription_contract() -> None:
    client, _, verifier = build_client()
    product = client.post(
        "/api/v1/studios/studio-1/games/game_1/monetization/products",
        json={
            "product_id": "coins_pack",
            "name": "Coins Pack",
            "kind": "consumable",
            "price_amount": 499,
            "currency": "USD",
            "provider_product_ids": {"apple": "apple_coins_pack"},
            "grant_asset": "coins",
            "grant_amount": 100,
        },
    )
    assert product.status_code == 201
    pending = client.post(
        "/api/v1/games/game_1/players/player-1/purchases",
        headers={"Idempotency-Key": "idem-http-1"},
        json={"product_id": "coins_pack", "provider": "apple"},
    )
    assert pending.status_code == 201
    assert pending.json()["status"] == "pending"
    verifier.register(
        VerifiedPurchase(
            "apple",
            "txn-http-1",
            "apple_coins_pack",
            "player-1",
            "game_1",
            "studio-1",
            NOW,
            None,
            "sandbox",
        )
    )
    completed = client.post(
        f"/api/v1/games/game_1/players/player-1/purchases/{pending.json()['purchase_id']}/complete",
        json={"transaction_id": "txn-http-1"},
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"
    purchase_id = completed.json()["purchase_id"]
    read = client.get(f"/api/v1/studios/studio-1/games/game_1/monetization/purchases/{purchase_id}")
    assert read.status_code == 200
    refunded = client.post(
        f"/api/v1/studios/studio-1/games/game_1/monetization/purchases/{purchase_id}/refund",
        json={"reason": "requested", "support_case_id": "case-1"},
    )
    assert refunded.status_code == 200
    assert refunded.json()["status"] == "refunded"
    reconcile = client.post(
        "/api/v1/studios/studio-1/games/game_1/monetization/purchases/reconcile"
    )
    assert reconcile.status_code == 200
    assert reconcile.json()["ok"] is True
    support = client.get(
        "/api/v1/studios/studio-1/games/game_1/monetization/players/player-1/support-view",
        params={"support_case_id": "case-1"},
    )
    assert support.status_code == 200
    assert support.json()["purchases"][0]["status"] == "refunded"
    missing_case = client.get(
        "/api/v1/studios/studio-1/games/game_1/monetization/players/player-1/support-view"
    )
    assert missing_case.status_code == 422
