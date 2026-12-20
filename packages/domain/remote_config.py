"""Remote configuration overrides with allowlists, bounds, cohorts, and expiry."""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7

ALLOWED_FIELDS = frozenset(
    {
        "activation_window",
        "presentation_text_key",
        "ui_ordering",
        "event_enablement",
        "reward_multiplier",
        "offer_visibility",
        "tuning_parameter",
    }
)
FORBIDDEN_FIELDS = frozenset(
    {
        "identity",
        "entitlement",
        "formula_operator",
        "action_authority",
        "security_rule",
        "ledger_semantics",
        "item_ownership",
        "match_result_rule",
        "schema_structure",
    }
)


class RemoteConfigError(ValueError):
    """A remote override violated the mutable-field allowlist or its bounds."""


@dataclass(frozen=True, slots=True)
class FieldRule:
    """The schema-declared mutability contract for one remote field."""

    field: str
    kind: str  # window | text_key | ordering | boolean | multiplier | visibility | tuning
    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        if self.field not in ALLOWED_FIELDS:
            raise RemoteConfigError("field_not_liveops_mutable")
        if self.kind not in {
            "window",
            "text_key",
            "ordering",
            "boolean",
            "multiplier",
            "visibility",
            "tuning",
        }:
            raise RemoteConfigError("invalid_field_rule_kind")


@dataclass(frozen=True, slots=True)
class RemoteOverride:
    """One approved override targeting a cohort inside a UTC window."""

    override_id: str
    game_id: str
    field: str
    value: Any
    cohort: str
    owner: str
    reason: str
    approved_by: str
    start_at: datetime
    end_at: datetime
    created_at: datetime
    expired: bool = False
    killed: bool = False

    def __post_init__(self) -> None:
        if self.field in FORBIDDEN_FIELDS:
            raise RemoteConfigError("field_forbidden")
        if not self.game_id or not self.field or not self.cohort:
            raise RemoteConfigError("override_scope_required")
        if not self.reason or not self.owner or not self.approved_by:
            raise RemoteConfigError("override_accountability_required")
        if self.start_at >= self.end_at:
            raise RemoteConfigError("override_window_invalid")


class InMemoryRemoteConfigService:
    """Allowlist-enforced overrides with approvals, expiry, kill, and audit."""

    def __init__(self, rules: Iterable[FieldRule]) -> None:
        self._rules = {rule.field: rule for rule in rules}
        self._lock = threading.RLock()
        self._overrides: dict[str, RemoteOverride] = {}
        self._events: list[dict[str, Any]] = []

    def _emit(self, event_type: str, override: RemoteOverride, now: datetime) -> None:
        self._events.append(
            {
                "event_id": new_uuid7(),
                "type": event_type,
                "game_id": override.game_id,
                "override_id": override.override_id,
                "field": override.field,
                "value": override.value,
                "occurred_at": now,
            }
        )

    def create_override(
        self,
        game_id: str,
        field: str,
        value: Any,
        *,
        cohort: str,
        owner: str,
        reason: str,
        approved_by: str,
        start_at: datetime,
        end_at: datetime,
        now: datetime | None = None,
    ) -> RemoteOverride:
        clock = now or datetime.now(UTC)
        rule = self._rules.get(field)
        if rule is None:
            raise RemoteConfigError("field_not_liveops_mutable")
        if field in FORBIDDEN_FIELDS:
            raise RemoteConfigError("field_forbidden")
        if approved_by.startswith("ai:"):
            raise RemoteConfigError("approval_not_human")
        _validate_value(rule, value)
        override = RemoteOverride(
            new_uuid7(),
            game_id,
            field,
            value,
            cohort,
            owner,
            reason,
            approved_by,
            start_at,
            end_at,
            clock,
        )
        with self._lock:
            self._overrides[override.override_id] = override
            self._emit("remote.override_created.v1", override, clock)
            return override

    def expire_due(self, now: datetime | None = None) -> int:
        clock = now or datetime.now(UTC)
        expired = 0
        with self._lock:
            for key, override in list(self._overrides.items()):
                if not override.expired and not override.killed and clock >= override.end_at:
                    updated = replace(override, expired=True)
                    self._overrides[key] = updated
                    self._emit("remote.override_expired.v1", updated, clock)
                    expired += 1
        return expired

    def kill(
        self,
        override_id: str,
        *,
        actor: str,
        reason: str,
        now: datetime | None = None,
    ) -> RemoteOverride:
        clock = now or datetime.now(UTC)
        if not reason:
            raise RemoteConfigError("kill_reason_required")
        with self._lock:
            override = self._overrides.get(override_id)
            if override is None:
                raise RemoteConfigError("override_not_found")
            if override.killed:
                return override
            updated = replace(override, killed=True)
            self._overrides[override_id] = updated
            self._emit("remote.override_killed.v1", updated, clock)
            return updated

    def resolve(
        self,
        game_id: str,
        cohort: str,
        now: datetime | None = None,
    ) -> Mapping[str, Any]:
        """Return active override values merged over the definition defaults."""
        clock = now or datetime.now(UTC)
        resolved: dict[str, Any] = {}
        with self._lock:
            for override in self._overrides.values():
                if override.game_id != game_id or override.killed or override.expired:
                    continue
                if not override.start_at <= clock < override.end_at:
                    continue
                if override.cohort not in {cohort, "all"}:
                    continue
                resolved[override.field] = override.value
        return resolved

    def overrides(self) -> tuple[RemoteOverride, ...]:
        with self._lock:
            return tuple(self._overrides.values())

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)


def _validate_value(rule: FieldRule, value: Any) -> None:
    if rule.kind in {"multiplier", "tuning"}:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RemoteConfigError("value_type_invalid")
        if rule.minimum is not None and value < rule.minimum:
            raise RemoteConfigError("value_below_minimum")
        if rule.maximum is not None and value > rule.maximum:
            raise RemoteConfigError("value_above_maximum")
    elif rule.kind == "boolean":
        if not isinstance(value, bool):
            raise RemoteConfigError("value_type_invalid")
    elif rule.kind in {"text_key", "ordering", "window", "visibility"}:
        if not isinstance(value, str) and rule.kind != "window":
            raise RemoteConfigError("value_type_invalid")
        if rule.kind == "window" and not isinstance(value, Mapping):
            raise RemoteConfigError("value_type_invalid")
