"""Typed modifiers with stacking policies, scopes, duration hooks, and unlock ownership."""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

MODIFIER_POLICIES = frozenset({"stack", "max", "replace"})
MODIFIER_SCOPES = frozenset({"player", "game", "graph", "node", "quest", "achievement"})
MODIFIER_OPS = frozenset({"add", "multiply", "set"})


class ModifierError(ValueError):
    """A modifier, registry, or evaluation input violated its contract."""


def _logical_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value or "")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class ModifierDuration:
    """Duration hook: permanent, until a logical time, or until an event type fires."""

    permanent: bool = True
    until: datetime | None = None
    until_event_type: str | None = None

    @classmethod
    def always(cls) -> ModifierDuration:
        return cls()

    @classmethod
    def until_time(cls, until: Any) -> ModifierDuration:
        return cls(permanent=False, until=_logical_time(until))

    @classmethod
    def until_event(cls, event_type: str) -> ModifierDuration:
        if not event_type:
            raise ModifierError("invalid_modifier_duration")
        return cls(permanent=False, until_event_type=event_type)

    def active(
        self, *, logical_now: datetime | None = None, event_types: Iterable[str] = ()
    ) -> bool:
        if self.permanent:
            return True
        if self.until is not None:
            if logical_now is None:
                raise ModifierError("modifier_duration_time_required")
            return logical_now < self.until
        if self.until_event_type is not None:
            return self.until_event_type not in set(event_types)
        raise ModifierError("invalid_modifier_duration")


@dataclass(frozen=True, slots=True)
class Modifier:
    modifier_id: str
    kind: str
    scope: str
    owner_unlock_id: str
    priority: int = 0
    policy: str = "stack"
    scope_id: str | None = None
    value: Mapping[str, Any] = field(default_factory=dict)
    duration: ModifierDuration = field(default_factory=ModifierDuration.always)

    def __post_init__(self) -> None:
        if not self.modifier_id or len(self.modifier_id) > 128:
            raise ModifierError("invalid_modifier_id")
        if not self.kind or len(self.kind) > 128:
            raise ModifierError("invalid_modifier_kind")
        if self.scope not in MODIFIER_SCOPES:
            raise ModifierError("invalid_modifier_scope")
        if not self.owner_unlock_id:
            raise ModifierError("invalid_modifier_owner")
        if self.policy not in MODIFIER_POLICIES:
            raise ModifierError("invalid_modifier_policy")
        value = dict(self.value)
        operation = str(value.get("op", ""))
        if operation not in MODIFIER_OPS:
            raise ModifierError("invalid_modifier_operation")
        if not str(value.get("target", "")):
            raise ModifierError("invalid_modifier_target")
        if operation == "add" and (
            isinstance(value.get("amount"), bool) or not isinstance(value.get("amount"), int)
        ):
            raise ModifierError("invalid_modifier_amount")
        if operation == "multiply":
            numerator = value.get("numerator")
            denominator = value.get("denominator", 1)
            if (
                isinstance(numerator, bool)
                or not isinstance(numerator, int)
                or isinstance(denominator, bool)
                or not isinstance(denominator, int)
                or numerator < 0
                or denominator <= 0
            ):
                raise ModifierError("invalid_multiplier_amount")
        if operation == "set" and (
            isinstance(value.get("amount"), bool) or not isinstance(value.get("amount"), int)
        ):
            raise ModifierError("invalid_modifier_amount")
        object.__setattr__(self, "value", value)


@dataclass(frozen=True, slots=True)
class UnlockRegistry:
    """Maps unlockable IDs (progression nodes or achievements) to owned modifiers."""

    registrations: Mapping[str, tuple[Modifier, ...]]

    @classmethod
    def build(cls, registrations: Mapping[str, Iterable[Modifier]]) -> UnlockRegistry:
        seen: dict[str, str] = {}
        frozen: dict[str, tuple[Modifier, ...]] = {}
        for unlock_id, modifiers in sorted(registrations.items()):
            if not unlock_id:
                raise ModifierError("invalid_unlock_id")
            owned: list[Modifier] = []
            for modifier in modifiers:
                if modifier.owner_unlock_id != unlock_id:
                    raise ModifierError("modifier_ownership_conflict")
                if modifier.modifier_id in seen:
                    raise ModifierError("duplicate_modifier_registration")
                seen[modifier.modifier_id] = unlock_id
                owned.append(modifier)
            frozen[unlock_id] = tuple(owned)
        registry = cls(frozen)
        registry._reject_policy_conflicts()
        return registry

    def _reject_policy_conflicts(self) -> None:
        policies: dict[str, set[str]] = {}
        for modifiers in self.registrations.values():
            for modifier in modifiers:
                target = str(modifier.value["target"])
                policies.setdefault(target, set()).add(modifier.policy)
        if any(len(values) > 1 for values in policies.values()):
            raise ModifierError("modifier_policy_conflict")

    def modifiers_for(self, unlock_id: str) -> tuple[Modifier, ...]:
        return self.registrations.get(unlock_id, ())

    def owner_of(self, modifier_id: str) -> str | None:
        for unlock_id, modifiers in self.registrations.items():
            if any(modifier.modifier_id == modifier_id for modifier in modifiers):
                return unlock_id
        return None


@dataclass(frozen=True, slots=True)
class AppliedModifier:
    modifier_id: str
    target: str
    contribution: int


@dataclass(frozen=True, slots=True)
class ModifierEvaluation:
    values: Mapping[str, int]
    applied: tuple[AppliedModifier, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "values": dict(self.values),
            "applied": [
                {
                    "modifier_id": item.modifier_id,
                    "target": item.target,
                    "contribution": item.contribution,
                }
                for item in self.applied
            ],
        }


def evaluate_modifiers(
    registry: UnlockRegistry,
    unlocked_ids: Iterable[str],
    base_values: Mapping[str, int],
    *,
    scope: str,
    scope_id: str | None = None,
    logical_now: datetime | None = None,
    event_types: Iterable[str] = (),
) -> ModifierEvaluation:
    """Apply owned, in-scope, duration-active modifiers deterministically.

    Modifier ordering is stable by priority (descending) and then modifier ID
    (ascending). All modifiers targeting one value must share one stacking
    policy: `stack` applies every contribution, `max` applies only the largest
    single contribution, and `replace` applies only the highest-priority one.
    """
    if scope not in MODIFIER_SCOPES:
        raise ModifierError("invalid_modifier_scope")
    active: list[Modifier] = []
    for unlock_id in sorted(set(unlocked_ids)):
        for modifier in registry.modifiers_for(unlock_id):
            if modifier.scope != scope and modifier.scope != "player":
                continue
            if modifier.scope == scope and modifier.scope_id is not None:
                if scope_id is None or modifier.scope_id != scope_id:
                    continue
            if not modifier.duration.active(logical_now=logical_now, event_types=event_types):
                continue
            active.append(modifier)
    active.sort(key=lambda modifier: (-modifier.priority, modifier.modifier_id))
    grouped: dict[str, list[Modifier]] = {}
    for modifier in active:
        target = str(modifier.value["target"])
        policies = {item.policy for item in [*grouped.setdefault(target, []), modifier]}
        if len(policies) > 1:
            raise ModifierError("modifier_policy_conflict")
        grouped[target].append(modifier)

    def contribution(modifier: Modifier, current: int) -> int:
        operation = str(modifier.value["op"])
        if operation == "add":
            return int(modifier.value["amount"])
        if operation == "multiply":
            numerator = int(modifier.value["numerator"])
            denominator = int(modifier.value.get("denominator", 1))
            return current * numerator // denominator - current
        return int(modifier.value["amount"]) - current

    values: dict[str, int] = dict(base_values)
    contributions: list[tuple[Modifier, int]] = []
    for target in sorted(grouped):
        ordered = grouped[target]
        policy = ordered[0].policy
        base = values.get(target, 0)
        if policy == "stack":
            for modifier in ordered:
                delta = contribution(modifier, values.get(target, 0))
                values[target] = values.get(target, 0) + delta
                contributions.append((modifier, delta))
        elif policy == "max":
            winner = max(ordered, key=lambda item: (contribution(item, base), item.modifier_id))
            delta = contribution(winner, base)
            values[target] = base + delta
            contributions.append((winner, delta))
        else:
            first = ordered[0]
            delta = contribution(first, base)
            values[target] = base + delta
            contributions.append((first, delta))
    for value in values.values():
        if value < -(2**63) or value > 2**63 - 1:
            raise ModifierError("modifier_value_overflow")
    contributions.sort(key=lambda item: (-item[0].priority, item[0].modifier_id))
    applied = tuple(
        AppliedModifier(modifier.modifier_id, str(modifier.value["target"]), delta)
        for modifier, delta in contributions
    )
    return ModifierEvaluation(dict(sorted(values.items())), applied)


class InMemoryModifierProjection:
    """Tracks fired duration-hook event types per player scope for modifier expiry."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._fired: dict[tuple[str, str, str], set[str]] = {}

    def record_event(self, scope: Any, event_type: str) -> None:
        key = (scope.studio_id, scope.game_id, scope.player_id)
        with self._lock:
            self._fired.setdefault(key, set()).add(event_type)

    def event_types(self, scope: Any) -> frozenset[str]:
        key = (scope.studio_id, scope.game_id, scope.player_id)
        with self._lock:
            return frozenset(self._fired.get(key, set()))
