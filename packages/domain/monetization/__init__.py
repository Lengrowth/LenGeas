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

__all__ = [
    "AD_FORMATS",
    "AD_OUTCOMES",
    "AdConsent",
    "AdDecision",
    "AdError",
    "AdOutcomeRecord",
    "AdPlacement",
    "AdService",
    "Offer",
    "OfferEligibility",
    "OfferError",
    "OfferExposure",
    "OfferService",
]
