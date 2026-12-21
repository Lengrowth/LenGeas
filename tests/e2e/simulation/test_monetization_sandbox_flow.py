"""E2E: fixture store sandbox purchase, refund, and subscription lifecycle."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from packages.domain.economy import InMemoryEconomyLedger
from packages.domain.entitlements import InMemoryEntitlementRepository, VerifiedPurchase
from packages.domain.monetization import (
    InMemoryStoreVerifier,
    Product,
    ProductCatalog,
    PurchaseService,
)

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


def test_e2e_store_sandbox_purchase_subscription_and_support_flow() -> None:
    products = ProductCatalog()
    products.register(
        Product(
            "coins_pack",
            "game_1",
            "Coins Pack",
            "consumable",
            499,
            "USD",
            {"apple": "apple_coins_pack", "google": "google_coins_pack"},
            grant_asset="coins",
            grant_amount=100,
        )
    )
    products.register(
        Product(
            "vip_monthly",
            "game_1",
            "VIP Monthly",
            "subscription",
            999,
            "USD",
            {"apple": "apple_vip_monthly"},
            grant_asset="gems",
            grant_amount=50,
            subscription_period_days=30,
        )
    )
    entitlements = InMemoryEntitlementRepository()
    ledger = InMemoryEconomyLedger()
    verifier = InMemoryStoreVerifier()
    service = PurchaseService(products, entitlements, ledger, verifier=verifier, clock=lambda: NOW)
    verifier.register(
        VerifiedPurchase(
            "apple",
            "sandbox-txn-1",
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
        idempotency_key="sandbox-idem-1",
    )
    verifier.outage = True
    try:
        service.complete(pending.purchase_id, transaction_id="sandbox-txn-1")
    except Exception as error:
        assert str(error) == "receipt_verification_failed"
    else:  # pragma: no cover - the outage must fail closed
        raise AssertionError("provider outage did not fail closed")
    assert service.purchase(pending.purchase_id).status == "pending"
    verifier.outage = False
    completed = service.complete(pending.purchase_id, transaction_id="sandbox-txn-1")
    assert completed.status == "completed"
    assert ledger.balance("player:player-1:coins", "coins") == 100
    assert service.reconcile().ok is True

    expiry = NOW + timedelta(days=30)
    verifier.register(
        VerifiedPurchase(
            "apple",
            "sandbox-sub-1",
            "apple_vip_monthly",
            "player-1",
            "game_1",
            "studio-1",
            NOW,
            expiry,
            "sandbox",
        )
    )
    subscription = service.process_verified(
        VerifiedPurchase(
            "apple",
            "sandbox-sub-1",
            "apple_vip_monthly",
            "player-1",
            "game_1",
            "studio-1",
            NOW,
            expiry,
            "sandbox",
        ),
        idempotency_key="sandbox-sub-idem",
    )
    assert subscription.status == "completed"
    assert ledger.balance("player:player-1:gems", "gems") == 50
    expired = service.expire_entitlements(expiry + timedelta(seconds=1))
    assert [item.entitlement_id for item in expired] == [subscription.entitlement_id]
    renewal = service.renew_subscription(
        "apple",
        "sandbox-sub-1",
        renewal_transaction_id="sandbox-renew-1",
        expires_at=expiry + timedelta(days=30),
        now=expiry + timedelta(hours=2),
    )
    assert renewal.entitlement_id == subscription.entitlement_id
    refunded = service.refund(
        "apple",
        "sandbox-txn-1",
        reason="sandbox refund",
        actor="owner-1",
        support_case_id="sandbox-case",
    )
    assert refunded.status == "refunded"
    assert ledger.balance("player:player-1:coins", "coins") == 0
    report = service.reconcile()
    assert report.ok is True
    view = service.support_view("player-1", support_case_id="sandbox-case", actor="support-1")
    assert len(view["purchases"]) == 2
    assert any(entry["action"] == "support_access" for entry in service.audit_entries())
