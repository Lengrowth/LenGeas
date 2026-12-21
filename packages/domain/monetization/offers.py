"""Targeted offers with price localization, kill switches, and analytics."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7

_TARGETING_FIELDS = frozenset(
    {
        "segments",
        "countries",
        "min_account_age_days",
        "max_account_age_days",
        "player_ids",
        "exclude_player_ids",
    }
)
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")


class OfferError(ValueError):
    """An offer violated its targeting, price, or lifecycle contract."""


def _aware(value: datetime, code: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise OfferError(code)
    return value.astimezone(UTC)


def _bounded_list(value: Any, code: str, *, limit: int = 200) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > limit:
        raise OfferError(code)
    if any(not isinstance(item, str) or not item or len(item) > 64 for item in value):
        raise OfferError(code)
    return tuple(str(item) for item in value)


@dataclass(frozen=True, slots=True)
class Offer:
    offer_id: str
    game_id: str
    name: str
    product_ids: tuple[str, ...]
    base_price_amount: int
    currency: str
    start_at: datetime
    end_at: datetime
    price_localization: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    targeting: Mapping[str, Any] = field(default_factory=dict)
    enabled: bool = True
    killed: bool = False
    purchase_limit: int | None = None
    version: int = 1
    studio_id: str = ""

    def __post_init__(self) -> None:
        if not self.offer_id or len(self.offer_id) > 128:
            raise OfferError("offer_id_invalid")
        if not self.game_id or not self.name:
            raise OfferError("offer_scope_required")
        if len(self.studio_id) > 128:
            raise OfferError("offer_studio_id_invalid")
        if (
            not self.product_ids
            or len(self.product_ids) > 50
            or len(set(self.product_ids)) != len(self.product_ids)
            or any(not item or len(item) > 128 for item in self.product_ids)
        ):
            raise OfferError("offer_products_invalid")
        if isinstance(self.base_price_amount, bool) or self.base_price_amount < 0:
            raise OfferError("offer_price_invalid")
        if not _CURRENCY.fullmatch(self.currency):
            raise OfferError("offer_currency_invalid")
        if self.purchase_limit is not None and (
            isinstance(self.purchase_limit, bool) or self.purchase_limit < 1
        ):
            raise OfferError("offer_purchase_limit_invalid")
        if self.version < 1:
            raise OfferError("offer_version_invalid")
        start = _aware(self.start_at, "offer_window_invalid")
        end = _aware(self.end_at, "offer_window_invalid")
        if start >= end:
            raise OfferError("offer_window_invalid")
        object.__setattr__(self, "start_at", start)
        object.__setattr__(self, "end_at", end)
        localization = dict(self.price_localization or {})
        if len(localization) > 250:
            raise OfferError("offer_localization_invalid")
        normalized_localization: dict[str, dict[str, Any]] = {}
        for country, entry in localization.items():
            if country != "*" and not _COUNTRY.fullmatch(str(country)):
                raise OfferError("offer_localization_country_invalid")
            if not isinstance(entry, Mapping):
                raise OfferError("offer_localization_invalid")
            amount = entry.get("amount")
            currency = str(entry.get("currency", self.currency))
            if (
                isinstance(amount, bool)
                or not isinstance(amount, int)
                or amount < 0
                or not _CURRENCY.fullmatch(currency)
            ):
                raise OfferError("offer_localization_invalid")
            normalized_localization[str(country)] = {
                "amount": amount,
                "currency": currency,
            }
        object.__setattr__(self, "price_localization", normalized_localization)
        targeting_raw = dict(self.targeting or {})
        unknown = sorted(set(targeting_raw) - _TARGETING_FIELDS)
        if unknown:
            raise OfferError("offer_targeting_field_invalid")
        targeting: dict[str, Any] = {}
        for key in ("segments", "countries", "player_ids", "exclude_player_ids"):
            if key in targeting_raw:
                values = _bounded_list(targeting_raw[key], "offer_targeting_invalid")
                if key == "countries" and any(not _COUNTRY.fullmatch(item) for item in values):
                    raise OfferError("offer_targeting_invalid")
                targeting[key] = values
        for key in ("min_account_age_days", "max_account_age_days"):
            if key in targeting_raw:
                value = targeting_raw[key]
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise OfferError("offer_targeting_invalid")
                targeting[key] = value
        if (
            "min_account_age_days" in targeting
            and "max_account_age_days" in targeting
            and targeting["min_account_age_days"] > targeting["max_account_age_days"]
        ):
            raise OfferError("offer_targeting_invalid")
        object.__setattr__(self, "targeting", targeting)

    def as_dict(self) -> dict[str, Any]:
        return {
            "offer_id": self.offer_id,
            "studio_id": self.studio_id,
            "game_id": self.game_id,
            "name": self.name,
            "product_ids": list(self.product_ids),
            "base_price_amount": self.base_price_amount,
            "currency": self.currency,
            "start_at": self.start_at.isoformat(),
            "end_at": self.end_at.isoformat(),
            "price_localization": {
                country: dict(entry) for country, entry in sorted(self.price_localization.items())
            },
            "targeting": dict(self.targeting),
            "enabled": self.enabled,
            "killed": self.killed,
            "purchase_limit": self.purchase_limit,
            "version": self.version,
        }


@dataclass(frozen=True, slots=True)
class OfferEligibility:
    offer_id: str
    game_id: str
    player_id: str
    price_amount: int
    currency: str
    localized: bool
    country: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "offer_id": self.offer_id,
            "game_id": self.game_id,
            "player_id": self.player_id,
            "price_amount": self.price_amount,
            "currency": self.currency,
            "localized": self.localized,
            "country": self.country,
        }


@dataclass(frozen=True, slots=True)
class OfferExposure:
    exposure_id: str
    offer_id: str
    game_id: str
    player_id: str
    country: str
    price_amount: int
    currency: str
    exposed_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "exposure_id": self.exposure_id,
            "offer_id": self.offer_id,
            "game_id": self.game_id,
            "player_id": self.player_id,
            "country": self.country,
            "price_amount": self.price_amount,
            "currency": self.currency,
            "exposed_at": self.exposed_at.isoformat(),
        }


class OfferService:
    """Targeted offers with localized prices, kill switches, and exposure analytics."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._offers: dict[str, Offer] = {}
        self._exposures: list[OfferExposure] = []
        self._events: list[dict[str, Any]] = []
        self._analytics: list[dict[str, Any]] = []

    def now(self) -> datetime:
        return self._clock()

    def _emit(
        self,
        event_type: str,
        offer: Offer,
        *,
        player_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        self._events.append(
            {
                "event_id": new_uuid7(),
                "type": event_type,
                "offer_id": offer.offer_id,
                "game_id": offer.game_id,
                "player_id": player_id,
                "occurred_at": (now or self.now()).isoformat(),
                **dict(detail or {}),
            }
        )

    def create(self, offer: Offer, *, now: datetime | None = None) -> Offer:
        with self._lock:
            if offer.offer_id in self._offers:
                raise OfferError("offer_exists")
            self._offers[offer.offer_id] = offer
            self._emit("monetization.offer_created.v1", offer, now=now)
            return offer

    def offer(self, offer_id: str) -> Offer:
        with self._lock:
            found = self._offers.get(offer_id)
        if found is None:
            raise OfferError("offer_not_found")
        return found

    def offers(self) -> tuple[Offer, ...]:
        with self._lock:
            return tuple(self._offers.values())

    def kill_switch(
        self,
        offer_id: str,
        *,
        actor: str,
        reason: str,
        now: datetime | None = None,
    ) -> Offer:
        if not reason:
            raise OfferError("offer_kill_reason_required")
        with self._lock:
            offer = self.offer(offer_id)
            if offer.killed:
                return offer
            updated = replace(offer, killed=True, enabled=False)
            self._offers[offer_id] = updated
            self._emit(
                "monetization.offer_killed.v1",
                updated,
                detail={"actor": actor, "reason": reason},
                now=now,
            )
            return updated

    @staticmethod
    def localized_price(offer: Offer, country: str) -> tuple[int, str, bool]:
        normalized = country.upper()
        if normalized in offer.price_localization:
            entry = offer.price_localization[normalized]
            return int(entry["amount"]), str(entry["currency"]), True
        if "*" in offer.price_localization:
            entry = offer.price_localization["*"]
            return int(entry["amount"]), str(entry["currency"]), True
        return offer.base_price_amount, offer.currency, False

    @staticmethod
    def _targeted(offer: Offer, player_id: str, context: Mapping[str, Any]) -> bool:
        targeting = offer.targeting
        if "player_ids" in targeting and player_id not in targeting["player_ids"]:
            return False
        if "exclude_player_ids" in targeting and player_id in targeting["exclude_player_ids"]:
            return False
        country = str(context.get("country", "")).upper()
        if "countries" in targeting:
            if not country or country not in targeting["countries"]:
                return False
        segments = context.get("segments")
        if isinstance(segments, str):
            segment_set = {segments}
        elif isinstance(segments, (list, tuple, set, frozenset)):
            segment_set = {str(item) for item in segments}
        else:
            segment_set = set()
        if "segments" in targeting and not (set(targeting["segments"]) & segment_set):
            return False
        age = context.get("account_age_days")
        if "min_account_age_days" in targeting:
            if (
                not isinstance(age, int)
                or isinstance(age, bool)
                or age < targeting["min_account_age_days"]
            ):
                return False
        if "max_account_age_days" in targeting:
            if (
                not isinstance(age, int)
                or isinstance(age, bool)
                or age > targeting["max_account_age_days"]
            ):
                return False
        return True

    def eligibility(
        self,
        offer_id: str,
        player_id: str,
        *,
        context: Mapping[str, Any],
        now: datetime | None = None,
    ) -> OfferEligibility | None:
        clock = _aware(now or self.now(), "offer_time_invalid")
        with self._lock:
            offer = self.offer(offer_id)
            if offer.killed or not offer.enabled:
                return None
            if not offer.start_at <= clock < offer.end_at:
                return None
            if not self._targeted(offer, player_id, context):
                return None
            country = str(context.get("country", "")).upper()
            amount, currency, localized = self.localized_price(offer, country)
            return OfferEligibility(
                offer.offer_id,
                offer.game_id,
                player_id,
                amount,
                currency,
                localized,
                country,
            )

    def eligible_offers(
        self,
        game_id: str,
        player_id: str,
        *,
        context: Mapping[str, Any],
        now: datetime | None = None,
        studio_id: str | None = None,
    ) -> tuple[OfferEligibility, ...]:
        clock = _aware(now or self.now(), "offer_time_invalid")
        with self._lock:
            found: list[OfferEligibility] = []
            for offer in sorted(
                (
                    item
                    for item in self._offers.values()
                    if item.game_id == game_id
                    and (studio_id is None or not item.studio_id or item.studio_id == studio_id)
                ),
                key=lambda item: item.offer_id,
            ):
                if offer.killed or not offer.enabled:
                    continue
                if not offer.start_at <= clock < offer.end_at:
                    continue
                if not self._targeted(offer, player_id, context):
                    continue
                country = str(context.get("country", "")).upper()
                amount, currency, localized = self.localized_price(offer, country)
                found.append(
                    OfferEligibility(
                        offer.offer_id,
                        game_id,
                        player_id,
                        amount,
                        currency,
                        localized,
                        country,
                    )
                )
            return tuple(found)

    def expose(
        self,
        offer_id: str,
        player_id: str,
        *,
        context: Mapping[str, Any],
        now: datetime | None = None,
    ) -> OfferExposure:
        clock = _aware(now or self.now(), "offer_time_invalid")
        with self._lock:
            offer = self.offer(offer_id)
            eligibility = self.eligibility(offer_id, player_id, context=context, now=clock)
            if eligibility is None:
                raise OfferError("offer_not_eligible")
            exposure = OfferExposure(
                new_uuid7(),
                offer.offer_id,
                offer.game_id,
                player_id,
                eligibility.country,
                eligibility.price_amount,
                eligibility.currency,
                clock,
            )
            self._exposures.append(exposure)
            self._emit(
                "monetization.offer_exposed.v1",
                offer,
                player_id=player_id,
                detail={
                    "country": eligibility.country,
                    "price_amount": eligibility.price_amount,
                    "currency": eligibility.currency,
                },
                now=clock,
            )
            self._analytics.append(
                {
                    "event": "offer_exposed",
                    "offer_id": offer.offer_id,
                    "player_id": player_id,
                    "country": eligibility.country,
                    "price_amount": eligibility.price_amount,
                    "currency": eligibility.currency,
                    "occurred_at": clock.isoformat(),
                }
            )
            return exposure

    def exposures(self, offer_id: str | None = None) -> tuple[OfferExposure, ...]:
        with self._lock:
            if offer_id is None:
                return tuple(self._exposures)
            return tuple(item for item in self._exposures if item.offer_id == offer_id)

    def analytics_events(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._analytics)

    def events(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._events)
