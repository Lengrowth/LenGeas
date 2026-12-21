"""Phase 11 ads and offers policy/state-machine tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.monetization import (
    AdConsent,
    AdError,
    AdPlacement,
    AdService,
    Offer,
    OfferError,
    OfferService,
)

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


def placement(**overrides: object) -> AdPlacement:
    defaults: dict[str, object] = {
        "placement_id": "rewarded_shop",
        "game_id": "game_1",
        "format": "rewarded",
        "reward_id": "coins_50",
        "frequency_cap_per_day": 3,
        "frequency_cap_per_session": 1,
        "min_interval_seconds": 60,
    }
    defaults.update(overrides)
    return AdPlacement(**defaults)  # type: ignore[arg-type]


def offer(**overrides: object) -> Offer:
    defaults: dict[str, object] = {
        "offer_id": "starter_pack",
        "game_id": "game_1",
        "name": "Starter Pack",
        "product_ids": ("starter_pack_sku",),
        "base_price_amount": 499,
        "currency": "USD",
        "start_at": NOW - timedelta(hours=1),
        "end_at": NOW + timedelta(days=1),
        "price_localization": {
            "DE": {"amount": 499, "currency": "EUR"},
            "*": {"amount": 599, "currency": "USD"},
        },
        "targeting": {
            "countries": ["US", "DE"],
            "segments": ["new_player"],
            "min_account_age_days": 0,
            "max_account_age_days": 30,
        },
    }
    defaults.update(overrides)
    return Offer(**defaults)  # type: ignore[arg-type]


def test_positive_rewarded_ad_requires_consent_and_grants_reward_once() -> None:
    grants: list[tuple[str, str, str]] = []
    service = AdService(
        clock=lambda: NOW,
        reward_handler=lambda player, reward, decision: grants.append((player, reward, decision)),
    )
    service.create_placement(placement())
    denied = service.request(
        "rewarded_shop",
        "player-1",
        consent=AdConsent("player-1", ad_consent=False),
        session_id="session-1",
    )
    assert denied.eligible is False
    assert denied.reason == "consent_required"
    with pytest.raises(AdError, match="ad_decision_not_eligible"):
        service.record_outcome(denied.decision_id, "completed")
    allowed = service.request(
        "rewarded_shop",
        "player-1",
        consent=AdConsent("player-1", ad_consent=True),
        session_id="session-1",
    )
    assert allowed.eligible is True
    shown = service.record_outcome(allowed.decision_id, "shown")
    assert shown.outcome == "shown"
    completed = service.record_outcome(allowed.decision_id, "completed")
    assert completed.reward_granted is True
    assert completed.reward_id == "coins_50"
    assert len(grants) == 1
    duplicate = service.record_outcome(allowed.decision_id, "completed")
    assert duplicate == completed
    assert len(grants) == 1
    with pytest.raises(AdError, match="ad_outcome_conflict"):
        service.record_outcome(allowed.decision_id, "failed")
    events = [event["type"] for event in service.events()]
    assert "monetization.ad_outcome.v1" in events
    analytics = service.analytics_events()
    assert any(item["event"] == "ad_rewarded" for item in analytics)
    assert all("revenue" not in str(item).lower() for item in analytics)


def test_failure_frequency_caps_session_cap_interval_and_personalization() -> None:
    service = AdService(clock=lambda: NOW)
    service.create_placement(
        placement(
            frequency_cap_per_day=2,
            frequency_cap_per_session=1,
            min_interval_seconds=3600,
        )
    )
    consent = AdConsent("player-1", ad_consent=True, personalized_consent=False)
    first = service.request(
        "rewarded_shop",
        "player-1",
        consent=consent,
        session_id="session-1",
        personalized=True,
    )
    assert first.eligible is False
    assert first.reason == "personalized_consent_required"
    eligible = service.request("rewarded_shop", "player-1", consent=consent, session_id="session-1")
    assert eligible.eligible is True
    service.record_outcome(eligible.decision_id, "shown")
    same_session = service.request(
        "rewarded_shop", "player-1", consent=consent, session_id="session-1"
    )
    assert same_session.reason == "session_cap_reached"
    too_soon = service.request("rewarded_shop", "player-1", consent=consent, session_id="session-2")
    assert too_soon.reason == "min_interval_not_elapsed"
    later = NOW + timedelta(hours=2)
    second = service.request(
        "rewarded_shop",
        "player-1",
        consent=consent,
        session_id="session-2",
        now=later,
    )
    assert second.eligible is True
    service.record_outcome(second.decision_id, "shown", now=later)
    third_time = later + timedelta(hours=2)
    third = service.request(
        "rewarded_shop",
        "player-1",
        consent=consent,
        session_id="session-3",
        now=third_time,
    )
    assert third.reason == "frequency_cap_reached"


def test_failure_frequency_caps_count_each_decision_once_after_completion() -> None:
    service = AdService(clock=lambda: NOW)
    service.create_placement(
        placement(
            frequency_cap_per_day=2,
            frequency_cap_per_session=1,
            min_interval_seconds=0,
        )
    )
    consent = AdConsent("player-1", ad_consent=True)
    first = service.request("rewarded_shop", "player-1", consent=consent, session_id="session-1")
    assert first.eligible is True
    service.record_outcome(first.decision_id, "shown")
    service.record_outcome(first.decision_id, "completed")
    same_session = service.request(
        "rewarded_shop", "player-1", consent=consent, session_id="session-1"
    )
    assert same_session.reason == "session_cap_reached"
    later = NOW + timedelta(hours=1)
    second = service.request(
        "rewarded_shop",
        "player-1",
        consent=consent,
        session_id="session-2",
        now=later,
    )
    assert second.eligible is True
    service.record_outcome(second.decision_id, "shown", now=later)
    service.record_outcome(second.decision_id, "completed", now=later)
    third = service.request(
        "rewarded_shop",
        "player-1",
        consent=consent,
        session_id="session-3",
        now=later + timedelta(hours=1),
    )
    assert third.reason == "frequency_cap_reached"


def test_positive_interstitial_state_machine_and_kill_switch() -> None:
    service = AdService(clock=lambda: NOW)
    service.create_placement(
        placement(
            placement_id="interstitial_level_end",
            format="interstitial",
            reward_id=None,
        )
    )
    consent = AdConsent("player-1", ad_consent=True)
    decision = service.request(
        "interstitial_level_end",
        "player-1",
        consent=consent,
        session_id="session-1",
    )
    assert decision.eligible is True
    with pytest.raises(AdError, match="ad_outcome_invalid"):
        service.record_outcome(decision.decision_id, "completed")
    shown = service.record_outcome(decision.decision_id, "shown")
    assert shown.reward_granted is False
    dismissed = service.record_outcome(decision.decision_id, "dismissed")
    assert dismissed.outcome == "dismissed"
    with pytest.raises(AdError, match="ad_outcome_conflict"):
        service.record_outcome(decision.decision_id, "clicked")
    killed = service.kill_switch("interstitial_level_end", actor="owner-1", reason="incident")
    assert killed.killed is True
    assert (
        service.kill_switch("interstitial_level_end", actor="owner-1", reason="incident again")
        == killed
    )
    denied = service.request(
        "interstitial_level_end",
        "player-2",
        consent=AdConsent("player-2", ad_consent=True),
        session_id="session-2",
    )
    assert denied.eligible is False
    assert denied.reason == "placement_killed"
    assert service.impression_summary()["shown"] == 1


def test_negative_ad_validation_fails_closed() -> None:
    with pytest.raises(AdError, match="ad_format_invalid"):
        placement(format="banner")
    with pytest.raises(AdError, match="ad_reward_id_required"):
        placement(reward_id=None)
    with pytest.raises(AdError, match="ad_frequency_cap_invalid"):
        placement(frequency_cap_per_day=0)
    with pytest.raises(AdError, match="ad_interval_invalid"):
        placement(min_interval_seconds=-1)
    service = AdService(clock=lambda: NOW)
    with pytest.raises(AdError, match="ad_placement_not_found"):
        service.request(
            "missing",
            "player-1",
            consent=AdConsent("player-1", ad_consent=True),
            session_id="s",
        )
    service.create_placement(placement())
    with pytest.raises(AdError, match="ad_placement_exists"):
        service.create_placement(placement())
    with pytest.raises(AdError, match="ad_kill_reason_required"):
        service.kill_switch("rewarded_shop", actor="owner-1", reason="")
    with pytest.raises(AdError, match="ad_outcome_invalid"):
        service.record_outcome("missing", "bogus")
    with pytest.raises(AdError, match="ad_decision_not_found"):
        service.record_outcome("missing", "shown")


def test_positive_offer_targeting_price_localization_and_exposure() -> None:
    service = OfferService(clock=lambda: NOW)
    service.create(offer())
    context = {
        "country": "DE",
        "segments": ["new_player"],
        "account_age_days": 3,
    }
    eligible = service.eligible_offers("game_1", "player-1", context=context)
    assert len(eligible) == 1
    assert eligible[0].price_amount == 499
    assert eligible[0].currency == "EUR"
    assert eligible[0].localized is True
    us = service.eligibility(
        "starter_pack",
        "player-1",
        context={"country": "US", "segments": ["new_player"], "account_age_days": 3},
    )
    assert us is not None and us.price_amount == 599 and us.currency == "USD"
    assert (
        service.eligible_offers(
            "game_1",
            "player-1",
            context={"country": "FR", "segments": ["new_player"], "account_age_days": 3},
        )
        == ()
    )
    assert (
        service.eligible_offers(
            "game_1",
            "player-1",
            context={"country": "DE", "segments": ["veteran"], "account_age_days": 3},
        )
        == ()
    )
    assert (
        service.eligible_offers(
            "game_1",
            "player-1",
            context={"country": "DE", "segments": ["new_player"], "account_age_days": 90},
        )
        == ()
    )
    exposure = service.expose("starter_pack", "player-1", context=context)
    assert exposure.price_amount == 499
    assert service.analytics_events()[0]["event"] == "offer_exposed"
    killed = service.kill_switch("starter_pack", actor="owner-1", reason="pricing error")
    assert killed.killed is True
    assert service.eligible_offers("game_1", "player-1", context=context) == ()
    with pytest.raises(OfferError, match="offer_not_eligible"):
        service.expose("starter_pack", "player-1", context=context)
    expired = service.eligibility(
        "starter_pack",
        "player-1",
        context=context,
        now=NOW + timedelta(days=2),
    )
    assert expired is None


def test_negative_offer_validation_fails_closed() -> None:
    with pytest.raises(OfferError, match="offer_products_invalid"):
        offer(product_ids=())
    with pytest.raises(OfferError, match="offer_price_invalid"):
        offer(base_price_amount=-1)
    with pytest.raises(OfferError, match="offer_currency_invalid"):
        offer(currency="usd")
    with pytest.raises(OfferError, match="offer_window_invalid"):
        offer(start_at=NOW, end_at=NOW - timedelta(hours=1))
    with pytest.raises(OfferError, match="offer_localization_invalid"):
        offer(price_localization={"DE": {"amount": -1, "currency": "EUR"}})
    with pytest.raises(OfferError, match="offer_localization_country_invalid"):
        offer(price_localization={"de": {"amount": 1, "currency": "EUR"}})
    with pytest.raises(OfferError, match="offer_targeting_field_invalid"):
        offer(targeting={"arbitrary_expression": "x"})
    with pytest.raises(OfferError, match="offer_targeting_invalid"):
        offer(targeting={"segments": "not-a-list"})
    with pytest.raises(OfferError, match="offer_targeting_invalid"):
        offer(targeting={"countries": ["DEU"]})
    service = OfferService(clock=lambda: NOW)
    service.create(offer())
    with pytest.raises(OfferError, match="offer_exists"):
        service.create(offer())
    with pytest.raises(OfferError, match="offer_not_found"):
        service.kill_switch("missing", actor="owner-1", reason="x")
    with pytest.raises(OfferError, match="offer_kill_reason_required"):
        service.kill_switch("starter_pack", actor="owner-1", reason="")
