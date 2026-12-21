"""Store product catalog, purchases, subscriptions, refunds, and reconciliation."""

from __future__ import annotations

import hashlib
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from packages.domain.economy import EconomyError, InMemoryEconomyLedger
from packages.domain.entitlements import (
    Entitlement,
    EntitlementError,
    EntitlementKind,
    InMemoryEntitlementRepository,
    VerifiedPurchase,
)
from packages.domain.ids import new_uuid7
from packages.domain.providers.store_receipts import ProviderError, ProviderWebhook
from packages.runtime.src.lengeas_runtime.serialization import canonical_bytes

PRODUCT_KINDS: tuple[EntitlementKind, ...] = ("permanent", "consumable", "subscription")
PURCHASE_STATUSES = ("pending", "completed", "failed", "refunded", "chargeback")
_CURRENCY = re.compile(r"^[A-Z]{3}$")


class PurchaseError(ValueError):
    """A product, purchase, refund, renewal, or reconciliation contract failed."""


class ReceiptVerificationError(ValueError):
    """The injected store receipt verifier could not verify a transaction."""


class ReceiptVerifier(Protocol):
    def verify(
        self,
        *,
        provider: str,
        transaction_id: str,
        product_id: str,
        player_id: str,
        game_id: str,
        studio_id: str,
    ) -> VerifiedPurchase: ...


def _aware(value: datetime, code: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise PurchaseError(code)
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class Product:
    product_id: str
    game_id: str
    name: str
    kind: str
    price_amount: int
    currency: str
    provider_product_ids: Mapping[str, str] = field(default_factory=dict)
    grant_asset: str | None = None
    grant_amount: int = 0
    subscription_period_days: int | None = None
    active: bool = True
    studio_id: str = ""

    def __post_init__(self) -> None:
        if not self.product_id or len(self.product_id) > 128:
            raise PurchaseError("product_id_invalid")
        if not self.game_id or not self.name:
            raise PurchaseError("product_scope_required")
        if len(self.studio_id) > 128:
            raise PurchaseError("product_studio_id_invalid")
        if self.kind not in PRODUCT_KINDS:
            raise PurchaseError("product_kind_invalid")
        if isinstance(self.price_amount, bool) or self.price_amount < 0:
            raise PurchaseError("product_price_invalid")
        if not _CURRENCY.fullmatch(self.currency):
            raise PurchaseError("product_currency_invalid")
        mapping = dict(self.provider_product_ids)
        if set(mapping) - {"apple", "google"} or any(
            not value or len(value) > 256 for value in mapping.values()
        ):
            raise PurchaseError("product_provider_mapping_invalid")
        object.__setattr__(self, "provider_product_ids", mapping)
        if isinstance(self.grant_amount, bool) or self.grant_amount < 0:
            raise PurchaseError("product_grant_invalid")
        if self.grant_amount > 0 and not self.grant_asset:
            raise PurchaseError("product_grant_asset_required")
        if self.grant_asset is not None and (not self.grant_asset or len(self.grant_asset) > 64):
            raise PurchaseError("product_grant_asset_invalid")
        if self.kind == "subscription":
            if (
                self.subscription_period_days is None
                or isinstance(self.subscription_period_days, bool)
                or self.subscription_period_days < 1
            ):
                raise PurchaseError("product_subscription_period_invalid")
        elif self.subscription_period_days is not None:
            raise PurchaseError("product_subscription_period_invalid")

    def as_dict(self) -> dict[str, Any]:
        return {
            "product_id": self.product_id,
            "studio_id": self.studio_id,
            "game_id": self.game_id,
            "name": self.name,
            "kind": self.kind,
            "price_amount": self.price_amount,
            "currency": self.currency,
            "provider_product_ids": dict(sorted(self.provider_product_ids.items())),
            "grant_asset": self.grant_asset,
            "grant_amount": self.grant_amount,
            "subscription_period_days": self.subscription_period_days,
            "active": self.active,
        }


class ProductCatalog:
    """Checked-in product catalog authority for purchase validation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._products: dict[str, Product] = {}

    def register(self, product: Product) -> Product:
        with self._lock:
            if product.product_id in self._products:
                raise PurchaseError("product_exists")
            for existing in self._products.values():
                for provider, store_id in product.provider_product_ids.items():
                    if existing.provider_product_ids.get(provider) == store_id:
                        raise PurchaseError("product_provider_mapping_duplicate")
            self._products[product.product_id] = product
            return product

    def product(self, product_id: str) -> Product:
        with self._lock:
            found = self._products.get(product_id)
        if found is None:
            raise PurchaseError("product_not_found")
        return found

    def resolve(self, provider: str, store_product_id: str) -> Product:
        with self._lock:
            direct = self._products.get(store_product_id)
            if direct is not None:
                return direct
            for product in self._products.values():
                if product.provider_product_ids.get(provider) == store_product_id:
                    return product
        raise PurchaseError("product_not_found")

    def products(
        self, game_id: str | None = None, *, studio_id: str | None = None
    ) -> tuple[Product, ...]:
        with self._lock:
            return tuple(
                product
                for product in self._products.values()
                if (game_id is None or product.game_id == game_id)
                and (studio_id is None or not product.studio_id or product.studio_id == studio_id)
            )


class InMemoryStoreVerifier:
    """Fixture store sandbox verifier with outage and mismatch injection."""

    def __init__(self) -> None:
        self._purchases: dict[str, VerifiedPurchase] = {}
        self.outage = False

    def register(self, purchase: VerifiedPurchase) -> None:
        self._purchases[purchase.provider_transaction_id] = purchase

    def verify(
        self,
        *,
        provider: str,
        transaction_id: str,
        product_id: str,
        player_id: str,
        game_id: str,
        studio_id: str,
    ) -> VerifiedPurchase:
        if self.outage:
            raise ProviderError("provider_outage")
        found = self._purchases.get(transaction_id)
        if found is None:
            raise ProviderError("transaction_not_found")
        if found.provider != provider:
            raise ProviderError("provider_mismatch")
        return found


@dataclass(frozen=True, slots=True)
class PurchaseRecord:
    purchase_id: str
    studio_id: str
    game_id: str
    player_id: str
    product_id: str
    kind: str
    provider: str
    provider_transaction_id: str
    status: str
    idempotency_key: str
    amount: int
    currency: str
    created_at: datetime
    receipt_id: str = ""
    entitlement_id: str = ""
    ledger_transaction_id: str | None = None
    completed_at: datetime | None = None
    revoked_at: datetime | None = None
    reason: str = ""
    support_case_id: str | None = None

    def __post_init__(self) -> None:
        if not self.purchase_id or not self.studio_id or not self.game_id or not self.player_id:
            raise PurchaseError("purchase_scope_required")
        if self.status not in PURCHASE_STATUSES:
            raise PurchaseError("purchase_status_invalid")
        if not self.idempotency_key:
            raise PurchaseError("purchase_idempotency_required")
        if self.status == "pending" and self.provider_transaction_id:
            raise PurchaseError("purchase_pending_transaction_invalid")
        if self.status in {"completed", "refunded", "chargeback"} and (
            not self.provider_transaction_id or not self.receipt_id or not self.entitlement_id
        ):
            raise PurchaseError("purchase_completion_identity_required")

    def as_dict(self) -> dict[str, Any]:
        return {
            "purchase_id": self.purchase_id,
            "studio_id": self.studio_id,
            "game_id": self.game_id,
            "player_id": self.player_id,
            "product_id": self.product_id,
            "kind": self.kind,
            "provider": self.provider,
            "provider_transaction_id": self.provider_transaction_id,
            "status": self.status,
            "idempotency_key": self.idempotency_key,
            "amount": self.amount,
            "currency": self.currency,
            "created_at": self.created_at.isoformat(),
            "receipt_id": self.receipt_id,
            "entitlement_id": self.entitlement_id,
            "ledger_transaction_id": self.ledger_transaction_id,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "revoked_at": self.revoked_at.isoformat() if self.revoked_at else None,
            "reason": self.reason,
            "support_case_id": self.support_case_id,
        }


@dataclass(frozen=True, slots=True)
class SubscriptionRenewal:
    renewal_id: str
    purchase_id: str
    provider: str
    provider_transaction_id: str
    renewal_transaction_id: str
    entitlement_id: str
    expires_at: datetime
    renewed_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "renewal_id": self.renewal_id,
            "purchase_id": self.purchase_id,
            "provider": self.provider,
            "provider_transaction_id": self.provider_transaction_id,
            "renewal_transaction_id": self.renewal_transaction_id,
            "entitlement_id": self.entitlement_id,
            "expires_at": self.expires_at.isoformat(),
            "renewed_at": self.renewed_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class PurchaseReconciliationReport:
    checked_at: datetime
    checked_counts: Mapping[str, int]
    findings: tuple[Mapping[str, Any], ...]
    ok: bool
    digest: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "checked_at": self.checked_at.isoformat(),
            "checked_counts": dict(self.checked_counts),
            "findings": [dict(item) for item in self.findings],
            "ok": self.ok,
            "digest": self.digest,
        }


class PurchaseService:
    """Provider-transaction-idempotent purchase/subscription lifecycle service."""

    def __init__(
        self,
        catalog: ProductCatalog,
        entitlements: InMemoryEntitlementRepository,
        ledger: InMemoryEconomyLedger | None = None,
        *,
        verifier: ReceiptVerifier | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._catalog = catalog
        self._entitlements = entitlements
        self._ledger = ledger
        self._verifier = verifier
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._purchases: dict[str, PurchaseRecord] = {}
        self._by_provider: dict[tuple[str, str], str] = {}
        self._by_idempotency: dict[tuple[str, str, str, str, str], str] = {}
        self._renewals: list[SubscriptionRenewal] = []
        self._renewal_keys: dict[tuple[str, str], SubscriptionRenewal] = {}
        self._expired_notified: set[str] = set()
        self._debts: list[dict[str, Any]] = []
        self._audit_entries: list[dict[str, Any]] = []
        self._events: list[dict[str, Any]] = []

    def now(self) -> datetime:
        return self._clock()

    def _audit(
        self,
        action: str,
        *,
        purchase_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
        actor: str = "purchase-service",
        support_case_id: str | None = None,
        now: datetime | None = None,
    ) -> None:
        self._audit_entries.append(
            {
                "audit_id": new_uuid7(),
                "action": action,
                "purchase_id": purchase_id,
                "actor": actor,
                "support_case_id": support_case_id,
                "detail": dict(detail or {}),
                "occurred_at": (now or self.now()).isoformat(),
            }
        )

    def _emit(
        self,
        event_type: str,
        record: PurchaseRecord,
        *,
        detail: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        self._events.append(
            {
                "event_id": new_uuid7(),
                "type": event_type,
                "purchase_id": record.purchase_id,
                "studio_id": record.studio_id,
                "game_id": record.game_id,
                "player_id": record.player_id,
                "product_id": record.product_id,
                "provider": record.provider,
                "provider_transaction_id": record.provider_transaction_id,
                "occurred_at": (now or self.now()).isoformat(),
                **dict(detail or {}),
            }
        )

    def pending_purchase(
        self,
        *,
        studio_id: str,
        game_id: str,
        player_id: str,
        product_id: str,
        provider: str,
        idempotency_key: str,
        now: datetime | None = None,
    ) -> PurchaseRecord:
        if provider not in {"apple", "google"}:
            raise PurchaseError("purchase_provider_invalid")
        product = self._catalog.product(product_id)
        if not product.active:
            raise PurchaseError("product_inactive")
        if product.game_id != game_id:
            raise PurchaseError("product_game_mismatch")
        if product.studio_id and product.studio_id != studio_id:
            raise PurchaseError("product_scope_mismatch")
        identity = (studio_id, game_id, player_id, provider, idempotency_key)
        with self._lock:
            existing_id = self._by_idempotency.get(identity)
            if existing_id is not None:
                existing = self._purchases[existing_id]
                if existing.product_id != product_id:
                    raise PurchaseError("purchase_idempotency_conflict")
                return existing
            clock = _aware(now or self.now(), "purchase_time_invalid")
            record = PurchaseRecord(
                new_uuid7(),
                studio_id,
                game_id,
                player_id,
                product.product_id,
                product.kind,
                provider,
                "",
                "pending",
                idempotency_key,
                product.price_amount,
                product.currency,
                clock,
            )
            self._purchases[record.purchase_id] = record
            self._by_idempotency[identity] = record.purchase_id
            self._emit("monetization.purchase_pending.v1", record, now=clock)
            self._audit("purchase_pending", purchase_id=record.purchase_id, now=clock)
            return record

    def purchase(self, purchase_id: str) -> PurchaseRecord:
        with self._lock:
            found = self._purchases.get(purchase_id)
        if found is None:
            raise PurchaseError("purchase_not_found")
        return found

    def purchases(self) -> tuple[PurchaseRecord, ...]:
        with self._lock:
            return tuple(self._purchases.values())

    def purchase_for_provider_transaction(
        self, provider: str, provider_transaction_id: str
    ) -> PurchaseRecord | None:
        with self._lock:
            purchase_id = self._by_provider.get((provider, provider_transaction_id))
            return self._purchases.get(purchase_id) if purchase_id is not None else None

    def complete(
        self,
        purchase_id: str,
        *,
        transaction_id: str,
        now: datetime | None = None,
    ) -> PurchaseRecord:
        record = self.purchase(purchase_id)
        if record.status == "completed":
            if transaction_id != record.provider_transaction_id:
                raise PurchaseError("provider_transaction_conflict")
            return record
        if record.status != "pending":
            raise PurchaseError("purchase_not_pending")
        if not transaction_id:
            raise PurchaseError("purchase_transaction_required")
        if self._verifier is None:
            raise PurchaseError("receipt_verifier_unavailable")
        try:
            verified = self._verifier.verify(
                provider=record.provider,
                transaction_id=transaction_id,
                product_id=record.product_id,
                player_id=record.player_id,
                game_id=record.game_id,
                studio_id=record.studio_id,
            )
        except (ProviderError, ReceiptVerificationError) as error:
            self._audit(
                "receipt_verification_failed",
                purchase_id=purchase_id,
                detail={"code": str(error)},
                now=now,
            )
            raise PurchaseError("receipt_verification_failed") from error
        if verified.provider_transaction_id != transaction_id:
            raise PurchaseError("purchase_transaction_mismatch")
        if (
            verified.provider != record.provider
            or verified.player_id != record.player_id
            or verified.game_id != record.game_id
            or verified.studio_id != record.studio_id
        ):
            raise PurchaseError("purchase_scope_mismatch")
        return self._complete_record(record, verified, now=now)

    def process_verified(
        self,
        purchase: VerifiedPurchase,
        *,
        idempotency_key: str,
        now: datetime | None = None,
    ) -> PurchaseRecord:
        if not idempotency_key:
            raise PurchaseError("purchase_idempotency_required")
        product = self._catalog.resolve(purchase.provider, purchase.product_id)
        if not product.active:
            raise PurchaseError("product_inactive")
        if product.game_id != purchase.game_id:
            raise PurchaseError("product_game_mismatch")
        if product.studio_id and product.studio_id != purchase.studio_id:
            raise PurchaseError("product_scope_mismatch")
        with self._lock:
            existing_id = self._by_provider.get(
                (purchase.provider, purchase.provider_transaction_id)
            )
            if existing_id is not None:
                existing = self._purchases[existing_id]
                if (
                    existing.product_id != product.product_id
                    or existing.player_id != purchase.player_id
                    or existing.game_id != purchase.game_id
                    or existing.studio_id != purchase.studio_id
                ):
                    raise PurchaseError("provider_transaction_conflict")
                if existing.status == "completed":
                    return existing
                return self._complete_record(existing, purchase, now=now)
            identity = (
                purchase.studio_id,
                purchase.game_id,
                purchase.player_id,
                purchase.provider,
                idempotency_key,
            )
            existing_id = self._by_idempotency.get(identity)
            if existing_id is not None:
                existing = self._purchases[existing_id]
                if existing.product_id != product.product_id:
                    raise PurchaseError("purchase_idempotency_conflict")
                if (
                    existing.status == "completed"
                    and existing.provider_transaction_id != purchase.provider_transaction_id
                ):
                    raise PurchaseError("provider_transaction_conflict")
                return self._complete_record(existing, purchase, now=now)
            clock = _aware(now or self.now(), "purchase_time_invalid")
            record = PurchaseRecord(
                new_uuid7(),
                purchase.studio_id,
                purchase.game_id,
                purchase.player_id,
                product.product_id,
                product.kind,
                purchase.provider,
                "",
                "pending",
                idempotency_key,
                product.price_amount,
                product.currency,
                clock,
            )
            self._purchases[record.purchase_id] = record
            self._by_idempotency[identity] = record.purchase_id
            return self._complete_record(record, purchase, now=clock)

    def _complete_record(
        self,
        record: PurchaseRecord,
        verified: VerifiedPurchase,
        *,
        now: datetime | None = None,
    ) -> PurchaseRecord:
        product = self._catalog.product(record.product_id)
        provider_product = product.provider_product_ids.get(record.provider)
        if verified.product_id not in {product.product_id, provider_product}:
            raise PurchaseError("purchase_product_mismatch")
        if (
            verified.provider != record.provider
            or verified.player_id != record.player_id
            or verified.game_id != record.game_id
            or verified.studio_id != record.studio_id
        ):
            raise PurchaseError("purchase_scope_mismatch")
        if product.kind == "subscription" and verified.expires_at is None:
            raise PurchaseError("purchase_subscription_expiry_required")
        canonical_purchase = (
            verified
            if verified.product_id == product.product_id
            else replace(verified, product_id=product.product_id)
        )
        with self._lock:
            existing_id = self._by_provider.get((record.provider, verified.provider_transaction_id))
            if existing_id is not None and existing_id != record.purchase_id:
                raise PurchaseError("provider_transaction_conflict")
            try:
                receipt, entitlement = self._entitlements.fulfill(
                    canonical_purchase,
                    kind=product.kind,  # type: ignore[arg-type]
                    idempotency_key=record.idempotency_key,
                )
            except EntitlementError as error:
                raise PurchaseError(str(error)) from error
            ledger_transaction_id: str | None = None
            if self._ledger is not None and product.grant_asset and product.grant_amount > 0:
                try:
                    transaction = self._ledger.post(
                        studio_id=record.studio_id,
                        game_id=record.game_id,
                        player_id=record.player_id,
                        idempotency_key=(
                            f"purchase:{record.provider}:{verified.provider_transaction_id}"
                        ),
                        entries=(
                            ("system_faucet", product.grant_asset, -product.grant_amount),
                            (
                                f"player:{record.player_id}:{product.grant_asset}",
                                product.grant_asset,
                                product.grant_amount,
                            ),
                        ),
                        reason="purchase_grant",
                        source="store_purchase",
                        actor_id=f"provider:{record.provider}",
                        definition_digest=hashlib.sha256(product.product_id.encode()).hexdigest(),
                    )
                except EconomyError as error:
                    raise PurchaseError(str(error)) from error
                ledger_transaction_id = transaction.transaction_id
            clock = _aware(now or self.now(), "purchase_time_invalid")
            completed = replace(
                record,
                provider_transaction_id=verified.provider_transaction_id,
                status="completed",
                receipt_id=receipt.receipt_id,
                entitlement_id=entitlement.entitlement_id,
                ledger_transaction_id=ledger_transaction_id,
                completed_at=clock,
            )
            self._purchases[record.purchase_id] = completed
            self._by_provider[(record.provider, verified.provider_transaction_id)] = (
                record.purchase_id
            )
            self._emit(
                "monetization.purchase_completed.v1",
                completed,
                detail={
                    "price_amount": product.price_amount,
                    "currency": product.currency,
                    "receipt_id": receipt.receipt_id,
                },
                now=clock,
            )
            self._audit(
                "purchase_completed",
                purchase_id=completed.purchase_id,
                detail={
                    "provider": completed.provider,
                    "product_id": completed.product_id,
                    "ledger_transaction_id": ledger_transaction_id,
                },
                now=clock,
            )
            return completed

    def _revoke(
        self,
        provider: str,
        provider_transaction_id: str,
        *,
        target_status: Literal["refunded", "chargeback"],
        reason: str,
        actor: str,
        support_case_id: str | None,
        now: datetime | None = None,
    ) -> PurchaseRecord:
        if not reason:
            raise PurchaseError("purchase_revocation_reason_required")
        with self._lock:
            purchase_id = self._by_provider.get((provider, provider_transaction_id))
            if purchase_id is None:
                raise PurchaseError("purchase_not_found")
            record = self._purchases[purchase_id]
            if record.status == target_status:
                return record
            if record.status != "completed":
                raise PurchaseError("purchase_not_completed")
            clock = _aware(now or self.now(), "purchase_time_invalid")
            revocation_reason: Literal["refund", "chargeback"] = (
                "refund" if target_status == "refunded" else "chargeback"
            )
            try:
                self._entitlements.revoke(
                    provider, provider_transaction_id, reason=revocation_reason
                )
            except EntitlementError as error:
                raise PurchaseError(str(error)) from error
            product = self._catalog.product(record.product_id)
            if (
                self._ledger is not None
                and record.ledger_transaction_id is not None
                and product.grant_amount > 0
            ):
                try:
                    self._ledger.compensate(
                        record.ledger_transaction_id,
                        idempotency_key=(f"{target_status}:{provider}:{provider_transaction_id}"),
                        actor_id=actor,
                    )
                except EconomyError as error:
                    if str(error) != "insufficient_balance":
                        raise PurchaseError(str(error)) from error
                    debt = {
                        "debt_id": new_uuid7(),
                        "purchase_id": record.purchase_id,
                        "player_id": record.player_id,
                        "asset_id": product.grant_asset,
                        "amount": product.grant_amount,
                        "status": "open",
                        "reason": target_status,
                        "created_at": clock.isoformat(),
                    }
                    self._debts.append(debt)
                    self._audit(
                        "purchase_debt_recorded",
                        purchase_id=record.purchase_id,
                        detail={"amount": product.grant_amount, "asset": product.grant_asset},
                        actor=actor,
                        support_case_id=support_case_id,
                        now=clock,
                    )
            updated = replace(
                record,
                status=target_status,
                revoked_at=clock,
                reason=reason,
                support_case_id=support_case_id,
            )
            self._purchases[record.purchase_id] = updated
            event_type = (
                "monetization.purchase_refunded.v1"
                if target_status == "refunded"
                else "monetization.purchase_chargeback.v1"
            )
            self._emit(
                event_type,
                updated,
                detail={"reason": reason},
                now=clock,
            )
            self._audit(
                f"purchase_{target_status}",
                purchase_id=updated.purchase_id,
                detail={"reason": reason},
                actor=actor,
                support_case_id=support_case_id,
                now=clock,
            )
            return updated

    def refund(
        self,
        provider: str,
        provider_transaction_id: str,
        *,
        reason: str,
        actor: str,
        support_case_id: str | None = None,
        now: datetime | None = None,
    ) -> PurchaseRecord:
        return self._revoke(
            provider,
            provider_transaction_id,
            target_status="refunded",
            reason=reason,
            actor=actor,
            support_case_id=support_case_id,
            now=now,
        )

    def chargeback(
        self,
        provider: str,
        provider_transaction_id: str,
        *,
        reason: str,
        actor: str,
        support_case_id: str | None = None,
        now: datetime | None = None,
    ) -> PurchaseRecord:
        return self._revoke(
            provider,
            provider_transaction_id,
            target_status="chargeback",
            reason=reason,
            actor=actor,
            support_case_id=support_case_id,
            now=now,
        )

    def renew_subscription(
        self,
        provider: str,
        provider_transaction_id: str,
        *,
        renewal_transaction_id: str,
        expires_at: datetime,
        now: datetime | None = None,
    ) -> SubscriptionRenewal:
        clock = _aware(now or self.now(), "purchase_time_invalid")
        expiry = _aware(expires_at, "renewal_expiry_invalid")
        with self._lock:
            purchase_id = self._by_provider.get((provider, provider_transaction_id))
            if purchase_id is None:
                raise PurchaseError("purchase_not_found")
            record = self._purchases[purchase_id]
            if record.kind != "subscription" or record.status != "completed":
                raise PurchaseError("purchase_not_subscription")
            key = (provider, renewal_transaction_id)
            previous = self._renewal_keys.get(key)
            if previous is not None:
                if (
                    previous.provider_transaction_id != provider_transaction_id
                    or previous.expires_at != expiry
                ):
                    raise PurchaseError("renewal_transaction_conflict")
                return previous
            try:
                entitlement = self._entitlements.renew(
                    provider,
                    provider_transaction_id,
                    renewal_transaction_id=renewal_transaction_id,
                    expires_at=expiry,
                    now=clock,
                )
            except EntitlementError as error:
                raise PurchaseError(str(error)) from error
            renewal = SubscriptionRenewal(
                new_uuid7(),
                record.purchase_id,
                provider,
                provider_transaction_id,
                renewal_transaction_id,
                entitlement.entitlement_id,
                expiry,
                clock,
            )
            self._renewals.append(renewal)
            self._renewal_keys[key] = renewal
            self._expired_notified.discard(entitlement.entitlement_id)
            self._emit(
                "monetization.subscription_renewed.v1",
                record,
                detail={
                    "renewal_transaction_id": renewal_transaction_id,
                    "expires_at": expiry.isoformat(),
                },
                now=clock,
            )
            self._audit(
                "subscription_renewed",
                purchase_id=record.purchase_id,
                detail={"renewal_transaction_id": renewal_transaction_id},
                now=clock,
            )
            return renewal

    def expire_entitlements(
        self,
        now: datetime | None = None,
        *,
        studio_id: str | None = None,
        game_id: str | None = None,
    ) -> tuple[Entitlement, ...]:
        clock = _aware(now or self.now(), "purchase_time_invalid")
        expired = self._entitlements.expire_due(clock, studio_id=studio_id, game_id=game_id)
        for entitlement in expired:
            with self._lock:
                if entitlement.entitlement_id in self._expired_notified:
                    continue
                self._expired_notified.add(entitlement.entitlement_id)
                purchase_id = self._by_provider.get(
                    (entitlement.provider, entitlement.provider_transaction_id)
                )
                if purchase_id is not None:
                    record = self._purchases[purchase_id]
                    self._emit(
                        "monetization.subscription_expired.v1",
                        record,
                        now=clock,
                    )
                    self._audit(
                        "subscription_expired",
                        purchase_id=purchase_id,
                        now=clock,
                    )
        return expired

    def apply_webhook(
        self,
        event: ProviderWebhook,
        *,
        outcome: Literal["refund", "chargeback"] | None = None,
        reason: str = "provider_webhook",
        actor: str = "provider_webhook",
        now: datetime | None = None,
    ) -> bool:
        """Accept one provider webhook idempotently and apply a revocation when named."""
        if outcome is not None:
            if not event.transaction_id:
                raise PurchaseError("purchase_transaction_required")
            purchase_id = self._by_provider.get((event.provider, event.transaction_id))
            if purchase_id is None:
                raise PurchaseError("purchase_not_found")
            target_status = "refunded" if outcome == "refund" else "chargeback"
            status = self._purchases[purchase_id].status
            if status not in {"completed", target_status}:
                raise PurchaseError("purchase_not_completed")
        try:
            accepted = self._entitlements.accept_webhook(
                event.provider, event.event_id, event.payload_digest
            )
        except EntitlementError as error:
            raise PurchaseError(str(error)) from error
        if not accepted:
            return False
        if outcome is not None and event.transaction_id:
            if outcome == "refund":
                self.refund(
                    event.provider,
                    event.transaction_id,
                    reason=reason,
                    actor=actor,
                    now=now,
                )
            else:
                self.chargeback(
                    event.provider,
                    event.transaction_id,
                    reason=reason,
                    actor=actor,
                    now=now,
                )
        return True

    def reconcile(
        self,
        *,
        now: datetime | None = None,
        studio_id: str | None = None,
        game_id: str | None = None,
    ) -> PurchaseReconciliationReport:
        clock = _aware(now or self.now(), "purchase_time_invalid")
        findings: list[dict[str, Any]] = []
        with self._lock:
            purchases = tuple(
                record
                for record in self._purchases.values()
                if (studio_id is None or record.studio_id == studio_id)
                and (game_id is None or record.game_id == game_id)
            )
            purchase_ids = {record.purchase_id for record in purchases}
            debts = tuple(debt for debt in self._debts if debt["purchase_id"] in purchase_ids)
            ledger_transactions = (
                {
                    item.transaction_id: item
                    for item in self._ledger.transactions()
                    if (studio_id is None or item.studio_id == studio_id)
                    and (game_id is None or item.game_id == game_id)
                }
                if self._ledger is not None
                else {}
            )
            entitlements = {
                (item.provider, item.provider_transaction_id): item
                for item in self._entitlements.all_entitlements()
                if (studio_id is None or item.studio_id == studio_id)
                and (game_id is None or item.game_id == game_id)
            }
            provider_counts: dict[tuple[str, str], int] = {}
            for record in purchases:
                if record.status in {"completed", "refunded", "chargeback"}:
                    key = (record.provider, record.provider_transaction_id)
                    provider_counts[key] = provider_counts.get(key, 0) + 1
                    entitlement = entitlements.get(key)
                    product = self._catalog.product(record.product_id)
                    if entitlement is None:
                        findings.append(
                            {
                                "code": "purchase_without_entitlement",
                                "purchase_id": record.purchase_id,
                            }
                        )
                    else:
                        if (
                            entitlement.kind != product.kind
                            or entitlement.product_id != product.product_id
                        ):
                            findings.append(
                                {
                                    "code": "entitlement_purchase_mismatch",
                                    "purchase_id": record.purchase_id,
                                }
                            )
                        if record.status == "completed" and entitlement.status == "revoked":
                            findings.append(
                                {
                                    "code": "entitlement_revoked_but_purchase_completed",
                                    "purchase_id": record.purchase_id,
                                }
                            )
                        expected_revocation = (
                            "refund" if record.status == "refunded" else "chargeback"
                        )
                        if record.status in {"refunded", "chargeback"} and (
                            entitlement.status != "revoked"
                            or entitlement.revocation_reason != expected_revocation
                        ):
                            findings.append(
                                {
                                    "code": "revocation_missing",
                                    "purchase_id": record.purchase_id,
                                }
                            )
                    if product.grant_amount > 0:
                        if record.ledger_transaction_id is None:
                            findings.append(
                                {
                                    "code": "purchase_without_ledger",
                                    "purchase_id": record.purchase_id,
                                }
                            )
                        elif record.ledger_transaction_id not in ledger_transactions:
                            findings.append(
                                {
                                    "code": "ledger_transaction_missing",
                                    "purchase_id": record.purchase_id,
                                }
                            )
                        elif record.status in {"refunded", "chargeback"}:
                            compensated = any(
                                item.compensates_transaction_id == record.ledger_transaction_id
                                for item in ledger_transactions.values()
                            )
                            debt_open = any(
                                debt["purchase_id"] == record.purchase_id
                                and debt["status"] == "open"
                                for debt in debts
                            )
                            if not compensated and not debt_open:
                                findings.append(
                                    {
                                        "code": "refund_without_compensation",
                                        "purchase_id": record.purchase_id,
                                    }
                                )
                elif record.status == "pending":
                    if record.entitlement_id:
                        findings.append(
                            {
                                "code": "pending_with_entitlement",
                                "purchase_id": record.purchase_id,
                            }
                        )
            for key, count in provider_counts.items():
                if count > 1:
                    findings.append(
                        {
                            "code": "duplicate_provider_transaction",
                            "provider": key[0],
                            "provider_transaction_id": key[1],
                            "count": count,
                        }
                    )
            for key in entitlements:
                if key not in {
                    (record.provider, record.provider_transaction_id)
                    for record in purchases
                    if record.provider_transaction_id
                }:
                    findings.append(
                        {
                            "code": "entitlement_without_purchase",
                            "provider": key[0],
                            "provider_transaction_id": key[1],
                        }
                    )
            if self._ledger is not None:
                try:
                    self._ledger.reconcile()
                except EconomyError:
                    findings.append({"code": "ledger_projection_mismatch"})
        payload = {
            "checked_at": clock.isoformat(),
            "checked_counts": {
                "purchases": len(purchases),
                "entitlements": len(entitlements),
                "debts": len(debts),
            },
            "findings": findings,
            "ok": not findings,
        }
        digest = hashlib.sha256(canonical_bytes(payload)).hexdigest()
        return PurchaseReconciliationReport(
            clock,
            payload["checked_counts"],  # type: ignore[arg-type]
            tuple(findings),
            not findings,
            digest,
        )

    def support_view(
        self,
        player_id: str,
        *,
        support_case_id: str,
        actor: str,
        studio_id: str | None = None,
        game_id: str | None = None,
    ) -> dict[str, Any]:
        if not support_case_id or not actor:
            raise PurchaseError("support_case_required")
        with self._lock:
            scoped_purchases = [
                record
                for record in self._purchases.values()
                if record.player_id == player_id
                and (studio_id is None or record.studio_id == studio_id)
                and (game_id is None or record.game_id == game_id)
            ]
            scoped_purchase_ids = {record.purchase_id for record in scoped_purchases}
            purchases = [record.as_dict() for record in scoped_purchases]
            entitlements = [
                {
                    "entitlement_id": item.entitlement_id,
                    "product_id": item.product_id,
                    "kind": item.kind,
                    "status": item.status,
                    "provider": item.provider,
                    "provider_transaction_id": item.provider_transaction_id,
                    "expires_at": item.expires_at.isoformat() if item.expires_at else None,
                    "revocation_reason": item.revocation_reason,
                }
                for item in self._entitlements.all_entitlements()
                if item.player_id == player_id
                and (studio_id is None or item.studio_id == studio_id)
                and (game_id is None or item.game_id == game_id)
            ]
            ledger = (
                [
                    {
                        "transaction_id": item.transaction_id,
                        "idempotency_key": item.idempotency_key,
                        "reason": item.reason,
                        "compensates_transaction_id": item.compensates_transaction_id,
                        "entries": [
                            {
                                "account_id": entry.account_id,
                                "asset_id": entry.asset_id,
                                "amount": entry.amount,
                            }
                            for entry in item.entries
                        ],
                    }
                    for item in self._ledger.transactions()
                    if item.player_id == player_id
                    and (studio_id is None or item.studio_id == studio_id)
                    and (game_id is None or item.game_id == game_id)
                ]
                if self._ledger is not None
                else []
            )
            debts = [
                dict(item)
                for item in self._debts
                if item["player_id"] == player_id and item["purchase_id"] in scoped_purchase_ids
            ]
            audit = [
                dict(item)
                for item in self._audit_entries
                if item.get("purchase_id") in scoped_purchase_ids
                or (
                    item.get("support_case_id") == support_case_id
                    and isinstance(item.get("detail"), Mapping)
                    and item["detail"].get("player_id") == player_id
                )
            ]
        access_id = new_uuid7()
        self._audit(
            "support_access",
            detail={"player_id": player_id, "support_case_id": support_case_id},
            actor=actor,
            support_case_id=support_case_id,
        )
        return {
            "support_access_id": access_id,
            "support_case_id": support_case_id,
            "actor": actor,
            "player_id": player_id,
            "purchases": purchases,
            "entitlements": entitlements,
            "ledger_transactions": ledger,
            "debts": debts,
            "related_audit": audit,
        }

    def renewals(self) -> tuple[SubscriptionRenewal, ...]:
        with self._lock:
            return tuple(self._renewals)

    def debts(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._debts)

    def audit_entries(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._audit_entries)

    def events(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._events)
