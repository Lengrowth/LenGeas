"""ICU MessageFormat 2 localization catalogs with fallback and validation."""

from __future__ import annotations

import hashlib
import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from packages.domain.ids import new_uuid7

PLACEHOLDER_PATTERN = re.compile(r"\{([^{}]+)\}")
ARGUMENT_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
REQUIRED_KEY_CLASSES = frozenset({"safety", "purchase", "legal"})


class LocalizationError(ValueError):
    """A catalog violated its key, argument, or fallback contract."""


@dataclass(frozen=True, slots=True)
class LocalizationCatalog:
    """One locale's catalog: flat message keys to ICU MF2 strings."""

    game_id: str
    locale: str
    messages: Mapping[str, str]
    digest: str

    def __post_init__(self) -> None:
        if not self.game_id or not self.locale:
            raise LocalizationError("catalog_scope_required")


def catalog_digest(game_id: str, locale: str, messages: Mapping[str, str]) -> str:
    import json

    payload = json.dumps(
        {"game_id": game_id, "locale": locale, "messages": dict(messages)},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def build_catalog(game_id: str, locale: str, messages: Mapping[str, str]) -> LocalizationCatalog:
    for key, value in messages.items():
        if not key or not isinstance(value, str):
            raise LocalizationError("catalog_entry_invalid")
        validate_message(value)
    return LocalizationCatalog(
        game_id, locale, dict(messages), catalog_digest(game_id, locale, messages)
    )


def _top_level_placeholders(message: str) -> list[str]:
    """Extract top-level `{...}` placeholders including nested branches."""
    placeholders: list[str] = []
    depth = 0
    start = -1
    for index, character in enumerate(message):
        if character == "{":
            if depth == 0:
                start = index
            depth += 1
        elif character == "}":
            depth -= 1
            if depth < 0:
                raise LocalizationError("message_braces_unbalanced")
            if depth == 0 and start >= 0:
                placeholders.append(message[start + 1 : index])
                start = -1
    if depth != 0:
        raise LocalizationError("message_braces_unbalanced")
    return placeholders


def _split_top_level(body: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for character in body:
        if character == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        if character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
        current.append(character)
    parts.append("".join(current))
    return [part.strip() for part in parts]


def validate_message(message: str) -> None:
    """Structural ICU MF2 checks: argument names, plural/select branches, markup."""
    for body in _top_level_placeholders(message):
        parts = _split_top_level(body)
        name = parts[0]
        if not ARGUMENT_NAME.fullmatch(name):
            raise LocalizationError("argument_name_invalid")
        if len(parts) > 1 and parts[1] not in {
            "plural",
            "select",
            "number",
            "date",
            "time",
            "string",
        }:
            raise LocalizationError("argument_function_invalid")
        if parts[1:2] == ["plural"] and "other" not in body:
            raise LocalizationError("plural_branch_missing")
        if parts[1:2] == ["select"] and "other" not in body:
            raise LocalizationError("select_branch_missing")


class InMemoryLocalizationService:
    """Catalog storage with fallback resolution and publication validation."""

    def __init__(self, *, source_locale: str, supported_locales: Iterable[str]) -> None:
        self._source = source_locale
        self._supported = tuple(supported_locales)
        if source_locale not in self._supported:
            raise LocalizationError("source_locale_not_supported")
        self._lock = threading.RLock()
        self._catalogs: dict[tuple[str, str], LocalizationCatalog] = {}
        self._events: list[dict[str, Any]] = []

    def add_catalog(self, catalog: LocalizationCatalog) -> LocalizationCatalog:
        with self._lock:
            existing = self._catalogs.get((catalog.game_id, catalog.locale))
            if existing is not None and existing.digest != catalog.digest:
                raise LocalizationError("catalog_digest_conflict")
            self._catalogs[(catalog.game_id, catalog.locale)] = catalog
            self._events.append(
                {
                    "event_id": new_uuid7(),
                    "type": "localization.catalog_added.v1",
                    "game_id": catalog.game_id,
                    "locale": catalog.locale,
                    "digest": catalog.digest,
                }
            )
            return catalog

    def resolve(
        self,
        game_id: str,
        locale: str,
        keys: Iterable[str],
    ) -> Mapping[str, str]:
        """Exact locale, then language, then source locale, then platform English."""
        chain = [locale]
        language = locale.split("-")[0]
        if language != locale:
            chain.append(language)
        chain.extend([self._source, "en"])
        resolved: dict[str, str] = {}
        with self._lock:
            for key in keys:
                for candidate in chain:
                    catalog = self._catalogs.get((game_id, candidate))
                    if catalog is not None and key in catalog.messages:
                        resolved[key] = catalog.messages[key]
                        break
        return resolved

    def validate_publication(
        self,
        game_id: str,
        player_visible_keys: Iterable[str],
        classified_keys: Mapping[str, str],
    ) -> Mapping[str, str]:
        """Every player-visible key in source locale; safety/legal keys everywhere."""
        problems: dict[str, str] = {}
        with self._lock:
            source = self._catalogs.get((game_id, self._source))
            if source is None:
                return {"source_catalog": "missing"}
            for key in player_visible_keys:
                if key not in source.messages:
                    problems[f"source:{key}"] = "missing"
                else:
                    used = [
                        locale
                        for locale in self._supported
                        if (game_id, locale) in self._catalogs
                        and key in self._catalogs[(game_id, locale)].messages
                    ]
                    if not used:
                        problems[f"fallback:{key}"] = "no_locale_covers_key"
            for key, key_class in classified_keys.items():
                if key_class in REQUIRED_KEY_CLASSES:
                    for locale in self._supported:
                        catalog = self._catalogs.get((game_id, locale))
                        if catalog is None or key not in catalog.messages:
                            problems[f"{locale}:{key}"] = "missing"
            return problems

    def unused_keys(self, game_id: str, referenced_keys: Iterable[str]) -> tuple[str, ...]:
        referenced = set(referenced_keys)
        unused: list[str] = []
        with self._lock:
            for (_, locale), catalog in sorted(self._catalogs.items()):
                if catalog.game_id != game_id:
                    continue
                for key in catalog.messages:
                    if key not in referenced:
                        unused.append(f"{locale}:{key}")
        return tuple(sorted(unused))

    def catalogs(self) -> tuple[LocalizationCatalog, ...]:
        with self._lock:
            return tuple(self._catalogs.values())

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)
