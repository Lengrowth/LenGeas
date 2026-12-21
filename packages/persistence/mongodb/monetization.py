"""MongoDB adapters for monetization catalog, ads, offers, and purchases."""

from __future__ import annotations

from typing import Any

from packages.domain.monetization import (
    AdDecision,
    AdOutcomeRecord,
    AdPlacement,
    Offer,
    OfferExposure,
    Product,
    PurchaseRecord,
    SubscriptionRenewal,
)


class MongoMonetizationRepository:
    """Documented monetization collections with idempotency and scope indexes."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.products = database.product_catalog
        self.ad_placements = database.ad_placements
        self.ad_decisions = database.ad_decisions
        self.ad_outcomes = database.ad_outcomes
        self.offers = database.offers
        self.offer_exposures = database.offer_exposures
        self.purchases = database.purchase_records
        self.renewals = database.subscription_renewals
        self.audit = database.purchase_audit

    async def ensure_indexes(self) -> None:
        await self.products.create_index(
            [("game_id", 1), ("product_id", 1)], unique=True, name="uq_product_game"
        )
        await self.ad_placements.create_index("placement_id", unique=True, name="uq_ad_placement")
        await self.ad_decisions.create_index("decision_id", unique=True, name="uq_ad_decision")
        await self.ad_outcomes.create_index(
            [("decision_id", 1), ("outcome_id", 1)], unique=True, name="uq_ad_outcome"
        )
        await self.offers.create_index("offer_id", unique=True, name="uq_offer_id")
        await self.offer_exposures.create_index(
            [("offer_id", 1), ("player_id", 1), ("exposed_at", -1)],
            name="offer_exposure_player",
        )
        await self.purchases.create_index("purchase_id", unique=True, name="uq_purchase_id")
        await self.purchases.create_index(
            [("provider", 1), ("provider_transaction_id", 1)],
            unique=True,
            partialFilterExpression={"provider_transaction_id": {"$type": "string", "$ne": ""}},
            name="uq_purchase_provider_transaction",
        )
        await self.purchases.create_index(
            [
                ("studio_id", 1),
                ("game_id", 1),
                ("player_id", 1),
                ("provider", 1),
                ("idempotency_key", 1),
            ],
            unique=True,
            name="uq_purchase_idempotency",
        )
        await self.renewals.create_index(
            [("provider", 1), ("renewal_transaction_id", 1)],
            unique=True,
            name="uq_subscription_renewal",
        )
        await self.audit.create_index(
            [("purchase_id", 1), ("occurred_at", -1)], name="purchase_audit_time"
        )

    async def save_product(self, product: Product) -> None:
        await self.products.update_one(
            {"game_id": product.game_id, "product_id": product.product_id},
            {"$set": product.as_dict()},
            upsert=True,
        )

    async def save_placement(self, placement: AdPlacement) -> None:
        await self.ad_placements.update_one(
            {"placement_id": placement.placement_id},
            {"$set": placement.as_dict()},
            upsert=True,
        )

    async def save_decision(self, decision: AdDecision) -> None:
        await self.ad_decisions.insert_one(decision.as_dict())

    async def save_ad_outcome(self, outcome: AdOutcomeRecord) -> None:
        await self.ad_outcomes.update_one(
            {"outcome_id": outcome.outcome_id},
            {"$set": outcome.as_dict()},
            upsert=True,
        )

    async def save_offer(self, offer: Offer) -> None:
        await self.offers.update_one(
            {"offer_id": offer.offer_id}, {"$set": offer.as_dict()}, upsert=True
        )

    async def save_offer_exposure(self, exposure: OfferExposure) -> None:
        await self.offer_exposures.insert_one(exposure.as_dict())

    async def save_purchase(self, record: PurchaseRecord) -> None:
        await self.purchases.update_one(
            {"purchase_id": record.purchase_id},
            {"$set": record.as_dict()},
            upsert=True,
        )

    async def save_renewal(self, renewal: SubscriptionRenewal) -> None:
        await self.renewals.update_one(
            {"renewal_id": renewal.renewal_id},
            {"$set": renewal.as_dict()},
            upsert=True,
        )

    async def record_audit(self, entry: dict[str, Any]) -> None:
        await self.audit.insert_one(dict(entry))
