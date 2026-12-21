"""Phase 11 purchase, subscription, refund, chargeback, and support tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.economy import InMemoryEconomyLedger
from packages.domain.entitlements import InMemoryEntitlementRepository, VerifiedPurchase
from packages.domain.monetization import (
    InMemoryStoreVerifier,
    Product,
    ProductCatalog,
    PurchaseError,
    PurchaseService,
)
from packages.domain.providers.store_receipts import ProviderWebhook

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


def catalog() -> ProductCatalog:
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
            "ad_free",
            "game_1",
            "Ad Free",
            "permanent",
            999,
            "USD",
            {"apple": "apple_ad_free"},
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
    return products


def verified(
    transaction_id: str,
    *,
    product_id: str = "coins_pack",
    provider: str = "apple",
    player_id: str = "player-1",
    expires_at: datetime | None = None,
) -> VerifiedPurchase:
    return VerifiedPurchase(
        provider,  # type: ignore[arg-type]
        transaction_id,
        product_id,
        player_id,
        "game_1",
        "studio-1",
        NOW,
        expires_at,
        "sandbox",
    )


def build() -> tuple[
    PurchaseService,
    ProductCatalog,
    InMemoryEntitlementRepository,
    InMemoryEconomyLedger,
    InMemoryStoreVerifier,
]:
    products = catalog()
    entitlements = InMemoryEntitlementRepository()
    ledger = InMemoryEconomyLedger()
    verifier = InMemoryStoreVerifier()
    service = PurchaseService(
        products,
        entitlements,
        ledger,
        verifier=verifier,
        clock=lambda: NOW,
    )
    return service, products, entitlements, ledger, verifier


def test_positive_pending_complete_outage_retry_and_idempotency() -> None:
    service, _, entitlements, ledger, verifier = build()
    pending = service.pending_purchase(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        product_id="coins_pack",
        provider="apple",
        idempotency_key="idem-1",
    )
    assert pending.status == "pending"
    replay = service.pending_purchase(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        product_id="coins_pack",
        provider="apple",
        idempotency_key="idem-1",
    )
    assert replay == pending
    verifier.register(verified("txn-1"))
    verifier.outage = True
    with pytest.raises(PurchaseError, match="receipt_verification_failed"):
        service.complete(pending.purchase_id, transaction_id="txn-1")
    assert service.purchase(pending.purchase_id).status == "pending"
    verifier.outage = False
    completed = service.complete(pending.purchase_id, transaction_id="txn-1")
    assert completed.status == "completed"
    assert completed.provider_transaction_id == "txn-1"
    assert completed.receipt_id and completed.entitlement_id
    assert completed.ledger_transaction_id is not None
    assert ledger.balance("player:player-1:coins", "coins") == 100
    entitlement = entitlements.find_by_provider_transaction("apple", "txn-1")
    assert entitlement is not None
    assert entitlement[1].kind == "consumable"
    assert entitlement[1].product_id == "coins_pack"
    again = service.complete(pending.purchase_id, transaction_id="txn-1")
    assert again == completed
    assert ledger.balance("player:player-1:coins", "coins") == 100
    assert len(ledger.transactions()) == 1
    assert service.reconcile().ok is True
    assert service.reconcile().findings == ()


def test_positive_provider_verified_flow_maps_store_product_ids() -> None:
    service, _, entitlements, ledger, _ = build()
    store_purchase = verified("txn-2", product_id="apple_coins_pack")
    completed = service.process_verified(store_purchase, idempotency_key="idem-2")
    assert completed.status == "completed"
    assert completed.product_id == "coins_pack"
    entitlement = entitlements.find_by_provider_transaction("apple", "txn-2")
    assert entitlement is not None
    assert entitlement[1].product_id == "coins_pack"
    replay = service.process_verified(store_purchase, idempotency_key="idem-2")
    assert replay == completed
    assert ledger.balance("player:player-1:coins", "coins") == 100
    conflicting = verified("txn-2", product_id="apple_ad_free", player_id="player-2")
    with pytest.raises(PurchaseError, match="provider_transaction_conflict"):
        service.process_verified(conflicting, idempotency_key="idem-3")


def test_positive_refund_revokes_entitlement_and_compensates_ledger() -> None:
    service, _, entitlements, ledger, _ = build()
    service.process_verified(verified("txn-refund"), idempotency_key="idem-refund")
    refunded = service.refund(
        "apple",
        "txn-refund",
        reason="player requested refund",
        actor="owner-1",
        support_case_id="case-1",
    )
    assert refunded.status == "refunded"
    assert refunded.revoked_at == NOW
    entitlement = entitlements.find_by_provider_transaction("apple", "txn-refund")
    assert entitlement is not None and entitlement[1].status == "revoked"
    assert entitlement[1].revocation_reason == "refund"
    assert ledger.balance("player:player-1:coins", "coins") == 0
    assert len(ledger.transactions()) == 2
    assert ledger.reconcile() is not None
    duplicate = service.refund("apple", "txn-refund", reason="duplicate webhook", actor="owner-1")
    assert duplicate == refunded
    assert len(ledger.transactions()) == 2
    assert service.reconcile().ok is True
    events = [event["type"] for event in service.events()]
    assert "monetization.purchase_refunded.v1" in events


def test_failure_chargeback_after_spend_records_debt_not_ledger_rewrite() -> None:
    service, _, _, ledger, _ = build()
    service.process_verified(verified("txn-chargeback"), idempotency_key="idem-cb")
    ledger.post(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        idempotency_key="spend-coins",
        entries=(
            ("player:player-1:coins", "coins", -100),
            ("system_sink", "coins", 100),
        ),
        reason="player_spend",
        source="player_action",
        actor_id="player-1",
        definition_digest="d" * 64,
    )
    chargeback = service.chargeback(
        "apple",
        "txn-chargeback",
        reason="bank chargeback",
        actor="owner-1",
    )
    assert chargeback.status == "chargeback"
    assert len(service.debts()) == 1
    assert service.debts()[0]["amount"] == 100
    assert service.debts()[0]["status"] == "open"
    assert len(ledger.transactions()) == 2  # grant + spend; no illegal negative compensation
    assert service.reconcile().ok is True
    events = [event["type"] for event in service.events()]
    assert "monetization.purchase_chargeback.v1" in events


def test_positive_subscription_renewal_expiry_and_idempotency() -> None:
    service, _, entitlements, _, _ = build()
    first_expiry = NOW + timedelta(days=30)
    service.process_verified(
        verified("sub-txn-1", product_id="vip_monthly", expires_at=first_expiry),
        idempotency_key="sub-idem-1",
    )
    assert service.reconcile().ok is True
    expired = service.expire_entitlements(first_expiry + timedelta(seconds=1))
    assert len(expired) == 1
    assert expired[0].status == "expired"
    renewal = service.renew_subscription(
        "apple",
        "sub-txn-1",
        renewal_transaction_id="sub-renew-1",
        expires_at=first_expiry + timedelta(days=30),
        now=first_expiry + timedelta(hours=1),
    )
    assert renewal.provider_transaction_id == "sub-txn-1"
    duplicate = service.renew_subscription(
        "apple",
        "sub-txn-1",
        renewal_transaction_id="sub-renew-1",
        expires_at=first_expiry + timedelta(days=30),
        now=first_expiry + timedelta(hours=1),
    )
    assert duplicate == renewal
    entitlement = entitlements.find_by_provider_transaction("apple", "sub-txn-1")
    assert entitlement is not None
    assert entitlement[1].status == "active"
    assert entitlement[1].expires_at == first_expiry + timedelta(days=30)
    with pytest.raises(PurchaseError, match="renewal_expiry_not_extended"):
        service.renew_subscription(
            "apple",
            "sub-txn-1",
            renewal_transaction_id="sub-renew-2",
            expires_at=first_expiry,
        )
    with pytest.raises(PurchaseError, match="renewal_transaction_conflict"):
        service.renew_subscription(
            "apple",
            "sub-txn-1",
            renewal_transaction_id="sub-renew-1",
            expires_at=first_expiry + timedelta(days=90),
        )
    events = [event["type"] for event in service.events()]
    assert "monetization.subscription_renewed.v1" in events
    assert "monetization.subscription_expired.v1" in events


def test_positive_webhook_idempotency_and_support_view() -> None:
    service, _, _, _, _ = build()
    service.process_verified(verified("txn-hook"), idempotency_key="idem-hook")
    webhook = ProviderWebhook("apple", "event-1", "txn-hook", "REFUND", "digest-1", NOW)
    assert service.apply_webhook(webhook, outcome="refund", reason="webhook refund") is True
    assert service.apply_webhook(webhook, outcome="refund", reason="webhook refund") is False
    assert service.purchase_for_provider_transaction("apple", "txn-hook").status == "refunded"  # type: ignore[union-attr]
    with pytest.raises(PurchaseError, match="webhook_replay_conflict"):
        service.apply_webhook(
            ProviderWebhook("apple", "event-1", "txn-hook", "REFUND", "digest-2", NOW),
            outcome="refund",
        )
    view = service.support_view("player-1", support_case_id="case-9", actor="support-1")
    assert view["support_case_id"] == "case-9"
    assert view["purchases"][0]["player_id"] == "player-1"
    assert view["entitlements"][0]["status"] == "revoked"
    assert any(entry["action"] == "support_access" for entry in service.audit_entries())
    with pytest.raises(PurchaseError, match="support_case_required"):
        service.support_view("player-1", support_case_id="", actor="support-1")


def test_failure_reconciliation_detects_orphan_entitlement_and_bad_state() -> None:
    service, _, entitlements, _, _ = build()
    entitlements.fulfill(
        verified("orphan-txn", product_id="ad_free"),
        kind="permanent",
        idempotency_key="orphan-idem",
    )
    report = service.reconcile()
    assert report.ok is False
    assert any(finding["code"] == "entitlement_without_purchase" for finding in report.findings)
    assert len(report.digest) == 64
    assert report.as_dict()["findings"]


def test_failure_duplicate_provider_transaction_across_purchases_and_idempotency() -> None:
    service, _, _, ledger, verifier = build()
    verifier.register(verified("txn-dup"))
    first = service.pending_purchase(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        product_id="coins_pack",
        provider="apple",
        idempotency_key="dup-idem-1",
    )
    second = service.pending_purchase(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        product_id="coins_pack",
        provider="apple",
        idempotency_key="dup-idem-2",
    )
    completed = service.complete(first.purchase_id, transaction_id="txn-dup")
    with pytest.raises(PurchaseError, match="provider_transaction_conflict"):
        service.complete(second.purchase_id, transaction_id="txn-dup")
    assert service.purchase(second.purchase_id).status == "pending"
    with pytest.raises(PurchaseError, match="provider_transaction_conflict"):
        service.complete(first.purchase_id, transaction_id="txn-other")
    assert ledger.balance("player:player-1:coins", "coins") == 100
    assert completed.status == "completed"
    service.process_verified(verified("txn-dup-2"), idempotency_key="idem-reuse")
    with pytest.raises(PurchaseError, match="provider_transaction_conflict"):
        service.process_verified(verified("txn-dup-3"), idempotency_key="idem-reuse")
    assert ledger.balance("player:player-1:coins", "coins") == 200


def test_positive_subscription_expiry_after_renewal_emits_again() -> None:
    service, _, _, _, _ = build()
    first_expiry = NOW + timedelta(days=30)
    service.process_verified(
        verified("sub-renew-expiry", product_id="vip_monthly", expires_at=first_expiry),
        idempotency_key="sub-renew-expiry-idem",
    )
    assert len(service.expire_entitlements(first_expiry + timedelta(seconds=1))) == 1
    renewed_expiry = first_expiry + timedelta(days=30)
    service.renew_subscription(
        "apple",
        "sub-renew-expiry",
        renewal_transaction_id="sub-renew-expiry-2",
        expires_at=renewed_expiry,
        now=first_expiry + timedelta(hours=1),
    )
    assert len(service.expire_entitlements(renewed_expiry + timedelta(seconds=1))) == 1
    expired_events = [
        event
        for event in service.events()
        if event["type"] == "monetization.subscription_expired.v1"
    ]
    assert len(expired_events) == 2


def test_negative_purchase_validation_fails_closed() -> None:
    with pytest.raises(PurchaseError, match="product_kind_invalid"):
        Product("x", "game_1", "X", "loot_box", 1, "USD")
    with pytest.raises(PurchaseError, match="product_currency_invalid"):
        Product("x", "game_1", "X", "consumable", 1, "usd")
    with pytest.raises(PurchaseError, match="product_price_invalid"):
        Product("x", "game_1", "X", "consumable", -1, "USD")
    with pytest.raises(PurchaseError, match="product_grant_asset_required"):
        Product("x", "game_1", "X", "consumable", 1, "USD", grant_amount=5)
    with pytest.raises(PurchaseError, match="product_subscription_period_invalid"):
        Product("x", "game_1", "X", "subscription", 1, "USD")
    with pytest.raises(PurchaseError, match="product_subscription_period_invalid"):
        Product("x", "game_1", "X", "permanent", 1, "USD", subscription_period_days=30)
    products = catalog()
    with pytest.raises(PurchaseError, match="product_exists"):
        products.register(Product("coins_pack", "game_1", "Dup", "consumable", 1, "USD"))
    with pytest.raises(PurchaseError, match="product_provider_mapping_duplicate"):
        products.register(
            Product(
                "other_pack",
                "game_1",
                "Other",
                "consumable",
                1,
                "USD",
                {"apple": "apple_coins_pack"},
            )
        )
    service, _, _, _, verifier = build()
    with pytest.raises(PurchaseError, match="product_not_found"):
        service.pending_purchase(
            studio_id="studio-1",
            game_id="game_1",
            player_id="player-1",
            product_id="missing",
            provider="apple",
            idempotency_key="x",
        )
    with pytest.raises(PurchaseError, match="purchase_provider_invalid"):
        service.pending_purchase(
            studio_id="studio-1",
            game_id="game_1",
            player_id="player-1",
            product_id="coins_pack",
            provider="steam",
            idempotency_key="x",
        )
    pending = service.pending_purchase(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        product_id="coins_pack",
        provider="apple",
        idempotency_key="idem-x",
    )
    with pytest.raises(PurchaseError, match="purchase_idempotency_conflict"):
        service.pending_purchase(
            studio_id="studio-1",
            game_id="game_1",
            player_id="player-1",
            product_id="ad_free",
            provider="apple",
            idempotency_key="idem-x",
        )
    with pytest.raises(PurchaseError, match="purchase_transaction_required"):
        service.complete(pending.purchase_id, transaction_id="")
    with pytest.raises(PurchaseError, match="purchase_not_found"):
        service.refund("apple", "missing", reason="x", actor="owner-1")
    with pytest.raises(PurchaseError, match="purchase_revocation_reason_required"):
        service.refund("apple", "missing", reason="", actor="owner-1")
    service.process_verified(verified("txn-adfree", product_id="ad_free"), idempotency_key="i")
    with pytest.raises(PurchaseError, match="purchase_not_subscription"):
        service.renew_subscription(
            "apple",
            "txn-adfree",
            renewal_transaction_id="renew-x",
            expires_at=NOW + timedelta(days=1),
        )
    with pytest.raises(PurchaseError, match="purchase_subscription_expiry_required"):
        service.process_verified(
            verified("sub-no-expiry", product_id="vip_monthly"), idempotency_key="i2"
        )
    with pytest.raises(PurchaseError, match="product_game_mismatch"):
        service.pending_purchase(
            studio_id="studio-1",
            game_id="game_2",
            player_id="player-1",
            product_id="coins_pack",
            provider="apple",
            idempotency_key="i3",
        )
    del verifier
