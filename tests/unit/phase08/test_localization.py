from __future__ import annotations

import pytest

from packages.domain.localization import (
    InMemoryLocalizationService,
    LocalizationError,
    build_catalog,
    catalog_digest,
)

EN = {
    "ui.welcome": "Welcome, {name}!",
    "ui.items": "{count, plural, one {One item} other {# items}}",
    "ui.lang": "{language, select, en {English} other {Translated}}",
    "safety.spending_limit": "Spending limit information",
    "purchase.confirm": "Confirm purchase",
    "legal.terms": "Terms of service",
}
DE = {
    "ui.welcome": "Willkommen, {name}!",
    "ui.items": "{count, plural, one {Ein Element} other {# Elemente}}",
    "ui.lang": "{language, select, en {Englisch} other {Übersetzt}}",
    "safety.spending_limit": "Informationen zum Ausgabenlimit",
    "purchase.confirm": "Kauf bestätigen",
    "legal.terms": "Nutzungsbedingungen",
}


def service() -> InMemoryLocalizationService:
    localization = InMemoryLocalizationService(
        source_locale="en", supported_locales=["en", "de", "de-AT"]
    )
    localization.add_catalog(build_catalog("game_1", "en", EN))
    localization.add_catalog(build_catalog("game_1", "de", DE))
    return localization


def test_catalog_digest_is_deterministic_and_order_insensitive() -> None:
    first = catalog_digest("game_1", "en", {"b": "2", "a": "1"})
    second = catalog_digest("game_1", "en", {"a": "1", "b": "2"})
    assert first == second
    assert catalog_digest("game_1", "en", {"a": "2"}) != first


def test_fallback_chain_exact_language_source_english() -> None:
    localization = service()
    localization.add_catalog(
        build_catalog(
            "game_1",
            "de-AT",
            {"ui.welcome": "Servus, {name}!"},
        )
    )
    resolved = localization.resolve("game_1", "de-AT", ["ui.welcome", "ui.items", "legal.terms"])
    assert resolved["ui.welcome"] == "Servus, {name}!"
    assert resolved["ui.items"] == "{count, plural, one {Ein Element} other {# Elemente}}"
    assert resolved["legal.terms"] == "Nutzungsbedingungen"
    assert localization.resolve("game_1", "de-AT", ["ui.lang"])["ui.lang"].startswith("{language")


def test_missing_key_resolves_to_nothing() -> None:
    localization = service()
    assert localization.resolve("game_1", "de", ["ui.unknown"]) == {}


def test_message_validation_rejects_bad_arguments_and_branches() -> None:
    with pytest.raises(LocalizationError, match="argument_name_invalid"):
        build_catalog("game_1", "en", {"bad": "{1-up}"})
    with pytest.raises(LocalizationError, match="plural_branch_missing"):
        build_catalog("game_1", "en", {"bad": "{count, plural, one {x}}"})
    with pytest.raises(LocalizationError, match="select_branch_missing"):
        build_catalog("game_1", "en", {"bad": "{kind, select, a {x}}"})
    with pytest.raises(LocalizationError, match="argument_function_invalid"):
        build_catalog("game_1", "en", {"bad": "{count, dance, one {x} other {y}}"})
    with pytest.raises(LocalizationError, match="message_braces_unbalanced"):
        build_catalog("game_1", "en", {"bad": "{count, plural, other {x}}" + "}"})


def test_publication_requires_source_keys_and_safety_keys_everywhere() -> None:
    localization = service()
    localization.add_catalog(
        build_catalog(
            "game_1",
            "de-AT",
            {
                "safety.spending_limit": "Informationen zum Ausgabenlimit",
                "purchase.confirm": "Kauf bestätigen",
                "legal.terms": "Nutzungsbedingungen",
            },
        )
    )
    problems = localization.validate_publication(
        "game_1",
        player_visible_keys=["ui.welcome", "ui.items", "ui.lang"],
        classified_keys={
            "safety.spending_limit": "safety",
            "purchase.confirm": "purchase",
            "legal.terms": "legal",
        },
    )
    assert problems == {}


def test_publication_reports_missing_safety_keys_per_locale() -> None:
    localization = service()
    localization.add_catalog(build_catalog("game_1", "de-AT", {"ui.welcome": "Servus, {name}!"}))
    problems = localization.validate_publication(
        "game_1",
        player_visible_keys=["ui.welcome"],
        classified_keys={"safety.spending_limit": "safety", "legal.terms": "legal"},
    )
    assert problems == {"de-AT:safety.spending_limit": "missing", "de-AT:legal.terms": "missing"}


def test_source_catalog_missing_fails_wholesale() -> None:
    empty = InMemoryLocalizationService(source_locale="en", supported_locales=["en"])
    problems = empty.validate_publication(
        "game_1", player_visible_keys=["ui.welcome"], classified_keys={}
    )
    assert problems == {"source_catalog": "missing"}


def test_unused_keys_are_reported_for_cleanup() -> None:
    localization = service()
    localization.add_catalog(build_catalog("game_1", "de-AT", {"ui.stale": "alt"}))
    unused = localization.unused_keys("game_1", ["ui.welcome"])
    assert "de-AT:ui.stale" in unused


def test_digest_conflict_is_rejected() -> None:
    localization = service()
    with pytest.raises(LocalizationError, match="catalog_digest_conflict"):
        localization.add_catalog(build_catalog("game_1", "en", {"ui.welcome": "Changed"}))


def test_source_locale_must_be_supported() -> None:
    with pytest.raises(LocalizationError, match="source_locale_not_supported"):
        InMemoryLocalizationService(source_locale="en", supported_locales=["de"])


def test_catalog_events_are_recorded() -> None:
    localization = service()
    types = [event["type"] for event in localization.events()]
    assert types.count("localization.catalog_added.v1") == 2
