"""Authenticated Phase 11 monetization routes: ads, offers, purchases, support."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Any, cast

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.domain.entitlements import VerifiedPurchase
from packages.domain.monetization import (
    AdConsent,
    AdError,
    AdPlacement,
    Offer,
    OfferError,
    Product,
    PurchaseError,
)

TrustedIdentity = Callable[[], Awaitable[tuple[Any, Any]]]

NOT_FOUND_CODES = frozenset(
    {
        "ad_placement_not_found",
        "ad_decision_not_found",
        "offer_not_found",
        "product_not_found",
        "purchase_not_found",
    }
)
CONFLICT_CODES = frozenset(
    {
        "ad_placement_exists",
        "offer_exists",
        "product_exists",
        "product_provider_mapping_duplicate",
        "purchase_idempotency_conflict",
        "provider_transaction_conflict",
        "renewal_transaction_conflict",
        "purchase_not_pending",
        "purchase_not_completed",
        "purchase_not_subscription",
    }
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AdPlacementBody(StrictModel):
    placement_id: str = Field(min_length=1, max_length=128)
    format: str = Field(pattern="^(rewarded|interstitial)$")
    reward_id: str | None = Field(default=None, max_length=128)
    frequency_cap_per_day: int = Field(default=10, ge=1)
    frequency_cap_per_session: int = Field(default=3, ge=1)
    min_interval_seconds: int = Field(default=30, ge=0)
    requires_consent: bool = True
    enabled: bool = True


class KillBody(StrictModel):
    reason: str = Field(min_length=1, max_length=512)


class OfferBody(StrictModel):
    offer_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    product_ids: list[str] = Field(min_length=1)
    base_price_amount: int = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)
    start_at: datetime
    end_at: datetime
    price_localization: dict[str, dict[str, Any]] = Field(default_factory=dict)
    targeting: dict[str, Any] = Field(default_factory=dict)
    purchase_limit: int | None = Field(default=None, ge=1)
    version: int = Field(default=1, ge=1)


class ProductBody(StrictModel):
    product_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    kind: str = Field(pattern="^(permanent|consumable|subscription)$")
    price_amount: int = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)
    provider_product_ids: dict[str, str] = Field(default_factory=dict)
    grant_asset: str | None = Field(default=None, max_length=64)
    grant_amount: int = Field(default=0, ge=0)
    subscription_period_days: int | None = Field(default=None, ge=1)
    active: bool = True


class AdRequestbody(StrictModel):
    session_id: str = Field(min_length=1, max_length=128)
    ad_consent: bool
    personalized_consent: bool = False
    personalized: bool = False


class AdOutcomeBody(StrictModel):
    outcome: str = Field(pattern="^(shown|completed|clicked|dismissed|skipped|failed)$")


class OfferContextBody(StrictModel):
    country: str = Field(default="", max_length=2)
    segments: list[str] = Field(default_factory=list)
    account_age_days: int | None = Field(default=None, ge=0)


class PendingPurchaseBody(StrictModel):
    product_id: str = Field(min_length=1, max_length=128)
    provider: str = Field(pattern="^(apple|google)$")


class CompletePurchaseBody(StrictModel):
    transaction_id: str = Field(min_length=1, max_length=256)


class VerifiedPurchaseBody(StrictModel):
    provider: str = Field(pattern="^(apple|google)$")
    provider_transaction_id: str = Field(min_length=1, max_length=256)
    product_id: str = Field(min_length=1, max_length=256)
    purchased_at: datetime
    expires_at: datetime | None = None
    environment: str = Field(pattern="^(sandbox|production)$")


class RevokeBody(StrictModel):
    reason: str = Field(min_length=1, max_length=512)
    support_case_id: str | None = Field(default=None, max_length=128)


class RenewBody(StrictModel):
    renewal_transaction_id: str = Field(min_length=1, max_length=256)
    expires_at: datetime


class ExpireBody(StrictModel):
    now: datetime | None = None


def _status(code: str) -> int:
    if code in NOT_FOUND_CODES:
        return 404
    if code in CONFLICT_CODES:
        return 409
    return 422


def _mapping(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], dict(value))


def create_monetization_router(
    ads: Any,
    offers: Any,
    purchases: Any,
    catalog: Any,
    trusted_identity: TrustedIdentity,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    async def identity() -> tuple[Any, Any]:
        try:
            result: tuple[Any, Any] = await trusted_identity()
        except Exception as error:
            raise HTTPException(401, detail={"code": "authentication_required"}) from error
        return result

    def studio_scope(who: tuple[Any, Any], studio_id: str) -> str:
        principal = who[0]
        actor_studio = str(getattr(principal, "studio_id", ""))
        if actor_studio != studio_id:
            raise HTTPException(403, detail={"code": "studio_scope_mismatch"})
        return actor_studio

    def actor_id(who: tuple[Any, Any]) -> str:
        return str(getattr(who[0], "actor_id", "") or "actor")

    @router.post(
        "/studios/{studio_id}/games/{game_id}/monetization/ads/placements",
        status_code=201,
    )
    async def create_placement(
        studio_id: str,
        game_id: str,
        body: AdPlacementBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            created = ads.create_placement(
                AdPlacement(
                    placement_id=body.placement_id,
                    game_id=game_id,
                    format=body.format,
                    reward_id=body.reward_id,
                    frequency_cap_per_day=body.frequency_cap_per_day,
                    frequency_cap_per_session=body.frequency_cap_per_session,
                    min_interval_seconds=body.min_interval_seconds,
                    requires_consent=body.requires_consent,
                    enabled=body.enabled,
                    studio_id=studio_id,
                )
            )
        except AdError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(created.as_dict())

    @router.get("/studios/{studio_id}/games/{game_id}/monetization/ads/placements")
    async def list_placements(
        studio_id: str,
        game_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        return {
            "placements": [
                placement.as_dict()
                for placement in ads.placements()
                if placement.game_id == game_id
                and (not placement.studio_id or placement.studio_id == studio_id)
            ]
        }

    @router.post(
        "/studios/{studio_id}/games/{game_id}/monetization/ads/placements/{placement_id}/kill"
    )
    async def kill_placement(
        studio_id: str,
        game_id: str,
        placement_id: str,
        body: KillBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            placement = ads.placement(placement_id)
        except AdError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if placement.game_id != game_id or (
            placement.studio_id and placement.studio_id != studio_id
        ):
            raise HTTPException(404, detail={"code": "ad_placement_not_found"})
        try:
            killed = ads.kill_switch(placement_id, actor=actor_id(who), reason=body.reason)
        except AdError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"placement_id": killed.placement_id, "killed": killed.killed}

    @router.post("/games/{game_id}/players/{player_id}/ads/{placement_id}/request")
    async def request_ad(
        game_id: str,
        player_id: str,
        placement_id: str,
        body: AdRequestbody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_id = str(getattr(who[0], "studio_id", ""))
        try:
            placement = ads.placement(placement_id)
        except AdError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if placement.game_id != game_id or (
            placement.studio_id and placement.studio_id != studio_id
        ):
            raise HTTPException(404, detail={"code": "ad_placement_not_found"})
        try:
            decision = ads.request(
                placement_id,
                player_id,
                consent=AdConsent(player_id, body.ad_consent, body.personalized_consent),
                session_id=body.session_id,
                personalized=body.personalized,
            )
        except AdError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(decision.as_dict())

    @router.post("/games/{game_id}/players/{player_id}/ads/decisions/{decision_id}/outcome")
    async def record_ad_outcome(
        game_id: str,
        player_id: str,
        decision_id: str,
        body: AdOutcomeBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_id = str(getattr(who[0], "studio_id", ""))
        try:
            decision = ads.decision(decision_id)
            placement = ads.placement(decision.placement_id)
        except AdError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if (
            decision.game_id != game_id
            or decision.player_id != player_id
            or (placement.studio_id and placement.studio_id != studio_id)
        ):
            raise HTTPException(404, detail={"code": "ad_decision_not_found"})
        try:
            record = ads.record_outcome(decision_id, body.outcome)
        except AdError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(record.as_dict())

    @router.post("/studios/{studio_id}/games/{game_id}/monetization/offers", status_code=201)
    async def create_offer(
        studio_id: str,
        game_id: str,
        body: OfferBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            created = offers.create(
                Offer(
                    offer_id=body.offer_id,
                    game_id=game_id,
                    name=body.name,
                    product_ids=tuple(body.product_ids),
                    base_price_amount=body.base_price_amount,
                    currency=body.currency,
                    start_at=body.start_at,
                    end_at=body.end_at,
                    price_localization=body.price_localization,
                    targeting=body.targeting,
                    purchase_limit=body.purchase_limit,
                    version=body.version,
                    studio_id=studio_id,
                )
            )
        except OfferError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(created.as_dict())

    @router.get("/studios/{studio_id}/games/{game_id}/monetization/offers")
    async def list_offers(
        studio_id: str,
        game_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        return {
            "offers": [
                offer.as_dict()
                for offer in offers.offers()
                if offer.game_id == game_id
                and (not offer.studio_id or offer.studio_id == studio_id)
            ]
        }

    @router.post("/studios/{studio_id}/games/{game_id}/monetization/offers/{offer_id}/kill")
    async def kill_offer(
        studio_id: str,
        game_id: str,
        offer_id: str,
        body: KillBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            offer = offers.offer(offer_id)
        except OfferError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if offer.game_id != game_id or (offer.studio_id and offer.studio_id != studio_id):
            raise HTTPException(404, detail={"code": "offer_not_found"})
        try:
            killed = offers.kill_switch(offer_id, actor=actor_id(who), reason=body.reason)
        except OfferError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"offer_id": killed.offer_id, "killed": killed.killed}

    @router.get("/games/{game_id}/players/{player_id}/offers")
    async def eligible_offers(
        game_id: str,
        player_id: str,
        country: str = "",
        segments: str = "",
        account_age_days: int | None = None,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_id = str(getattr(who[0], "studio_id", ""))
        context = {
            "country": country,
            "segments": [item for item in segments.split(",") if item],
            "account_age_days": account_age_days,
        }
        eligible = offers.eligible_offers(game_id, player_id, context=context, studio_id=studio_id)
        return {"offers": [item.as_dict() for item in eligible]}

    @router.post("/games/{game_id}/players/{player_id}/offers/{offer_id}/expose")
    async def expose_offer(
        game_id: str,
        player_id: str,
        offer_id: str,
        body: OfferContextBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_id = str(getattr(who[0], "studio_id", ""))
        try:
            offer = offers.offer(offer_id)
        except OfferError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if offer.game_id != game_id or (offer.studio_id and offer.studio_id != studio_id):
            raise HTTPException(404, detail={"code": "offer_not_found"})
        context = {
            "country": body.country,
            "segments": body.segments,
            "account_age_days": body.account_age_days,
        }
        try:
            exposure = offers.expose(offer_id, player_id, context=context)
        except OfferError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(exposure.as_dict())

    @router.post("/studios/{studio_id}/games/{game_id}/monetization/products", status_code=201)
    async def create_product(
        studio_id: str,
        game_id: str,
        body: ProductBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            created = catalog.register(
                Product(
                    product_id=body.product_id,
                    game_id=game_id,
                    name=body.name,
                    kind=body.kind,
                    price_amount=body.price_amount,
                    currency=body.currency,
                    provider_product_ids=body.provider_product_ids,
                    grant_asset=body.grant_asset,
                    grant_amount=body.grant_amount,
                    subscription_period_days=body.subscription_period_days,
                    active=body.active,
                    studio_id=studio_id,
                )
            )
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(created.as_dict())

    @router.get("/studios/{studio_id}/games/{game_id}/monetization/products")
    async def list_products(
        studio_id: str,
        game_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        return {
            "products": [item.as_dict() for item in catalog.products(game_id, studio_id=studio_id)]
        }

    @router.post("/games/{game_id}/players/{player_id}/purchases", status_code=201)
    async def create_pending_purchase(
        game_id: str,
        player_id: str,
        body: PendingPurchaseBody,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_id = str(getattr(who[0], "studio_id", ""))
        try:
            record = purchases.pending_purchase(
                studio_id=studio_id,
                game_id=game_id,
                player_id=player_id,
                product_id=body.product_id,
                provider=body.provider,
                idempotency_key=idempotency_key,
            )
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(record.as_dict())

    @router.post("/games/{game_id}/players/{player_id}/purchases/{purchase_id}/complete")
    async def complete_purchase(
        game_id: str,
        player_id: str,
        purchase_id: str,
        body: CompletePurchaseBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_id = str(getattr(who[0], "studio_id", ""))
        try:
            existing = purchases.purchase(purchase_id)
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if (
            existing.studio_id != studio_id
            or existing.game_id != game_id
            or existing.player_id != player_id
        ):
            raise HTTPException(404, detail={"code": "purchase_not_found"})
        try:
            record = purchases.complete(purchase_id, transaction_id=body.transaction_id)
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(record.as_dict())

    @router.post("/games/{game_id}/players/{player_id}/purchases/provider-verified")
    async def process_provider_verified(
        game_id: str,
        player_id: str,
        body: VerifiedPurchaseBody,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_id = str(getattr(who[0], "studio_id", ""))
        try:
            record = purchases.process_verified(
                VerifiedPurchase(
                    provider=body.provider,  # type: ignore[arg-type]
                    provider_transaction_id=body.provider_transaction_id,
                    product_id=body.product_id,
                    player_id=player_id,
                    game_id=game_id,
                    studio_id=studio_id,
                    purchased_at=body.purchased_at,
                    expires_at=body.expires_at,
                    environment=body.environment,  # type: ignore[arg-type]
                ),
                idempotency_key=idempotency_key,
            )
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(record.as_dict())

    @router.get("/studios/{studio_id}/games/{game_id}/monetization/purchases/{purchase_id}")
    async def read_purchase(
        studio_id: str,
        game_id: str,
        purchase_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            record = purchases.purchase(purchase_id)
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if record.studio_id != studio_id or record.game_id != game_id:
            raise HTTPException(404, detail={"code": "purchase_not_found"})
        return _mapping(record.as_dict())

    @router.post("/studios/{studio_id}/games/{game_id}/monetization/purchases/{purchase_id}/refund")
    async def refund_purchase(
        studio_id: str,
        game_id: str,
        purchase_id: str,
        body: RevokeBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            record = purchases.purchase(purchase_id)
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if record.studio_id != studio_id or record.game_id != game_id:
            raise HTTPException(404, detail={"code": "purchase_not_found"})
        try:
            updated = purchases.refund(
                record.provider,
                record.provider_transaction_id,
                reason=body.reason,
                actor=actor_id(who),
                support_case_id=body.support_case_id,
            )
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(updated.as_dict())

    @router.post(
        "/studios/{studio_id}/games/{game_id}/monetization/purchases/{purchase_id}/chargeback"
    )
    async def chargeback_purchase(
        studio_id: str,
        game_id: str,
        purchase_id: str,
        body: RevokeBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            record = purchases.purchase(purchase_id)
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if record.studio_id != studio_id or record.game_id != game_id:
            raise HTTPException(404, detail={"code": "purchase_not_found"})
        try:
            updated = purchases.chargeback(
                record.provider,
                record.provider_transaction_id,
                reason=body.reason,
                actor=actor_id(who),
                support_case_id=body.support_case_id,
            )
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(updated.as_dict())

    @router.post(
        "/studios/{studio_id}/games/{game_id}/monetization/subscriptions/"
        "{provider_transaction_id}/renew"
    )
    async def renew_subscription(
        studio_id: str,
        game_id: str,
        provider_transaction_id: str,
        body: RenewBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            record = purchases.purchase_for_provider_transaction(
                "apple", provider_transaction_id
            ) or purchases.purchase_for_provider_transaction("google", provider_transaction_id)
            if record is None or record.studio_id != studio_id or record.game_id != game_id:
                raise PurchaseError("purchase_not_found")
            renewal = purchases.renew_subscription(
                record.provider,
                provider_transaction_id,
                renewal_transaction_id=body.renewal_transaction_id,
                expires_at=body.expires_at,
            )
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(renewal.as_dict())

    @router.post("/studios/{studio_id}/games/{game_id}/monetization/entitlements/expire")
    async def expire_entitlements(
        studio_id: str,
        game_id: str,
        body: ExpireBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            expired = purchases.expire_entitlements(body.now, studio_id=studio_id, game_id=game_id)
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"expired": [item.entitlement_id for item in expired]}

    @router.post("/studios/{studio_id}/games/{game_id}/monetization/purchases/reconcile")
    async def reconcile_purchases(
        studio_id: str,
        game_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        report = purchases.reconcile(studio_id=studio_id, game_id=game_id)
        return _mapping(report.as_dict())

    @router.get(
        "/studios/{studio_id}/games/{game_id}/monetization/players/{player_id}/support-view"
    )
    async def support_view(
        studio_id: str,
        game_id: str,
        player_id: str,
        support_case_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        try:
            return _mapping(
                purchases.support_view(
                    player_id,
                    support_case_id=support_case_id,
                    actor=actor_id(who),
                    studio_id=studio_id,
                    game_id=game_id,
                )
            )
        except PurchaseError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error

    return router
