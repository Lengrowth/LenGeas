"""Monetization domain: ads, offers, purchases, subscriptions, and kill switches."""

from packages.domain.monetization.ads import (
    AD_FORMATS,
    AD_OUTCOMES,
    AdConsent,
    AdDecision,
    AdError,
    AdOutcomeRecord,
    AdPlacement,
    AdService,
)
from packages.domain.monetization.offers import (
    Offer,
    OfferEligibility,
    OfferError,
    OfferExposure,
    OfferService,
)
from packages.domain.monetization.purchases import (
    InMemoryStoreVerifier,
    Product,
    ProductCatalog,
    PurchaseError,
    PurchaseReconciliationReport,
    PurchaseRecord,
    PurchaseService,
    ReceiptVerificationError,
    ReceiptVerifier,
    SubscriptionRenewal,
)

__all__ = [
    "AD_FORMATS",
    "AD_OUTCOMES",
    "AdConsent",
    "AdDecision",
    "AdError",
    "AdOutcomeRecord",
    "AdPlacement",
    "AdService",
    "InMemoryStoreVerifier",
    "Offer",
    "OfferEligibility",
    "OfferError",
    "OfferExposure",
    "OfferService",
    "Product",
    "ProductCatalog",
    "PurchaseError",
    "PurchaseRecord",
    "PurchaseReconciliationReport",
    "PurchaseService",
    "ReceiptVerificationError",
    "ReceiptVerifier",
    "SubscriptionRenewal",
]
