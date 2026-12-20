"""Quest lifecycle, objectives, counters, deadlines, claims, and event pinning."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7
from packages.domain.player_state import PlayerStateScope

QUEST_STATUSES = frozenset({"available", "active", "completed", "claimed", "expired"})


class QuestError(ValueError):
    """A quest operation violated its lifecycle, counter, or pinning contract."""


@dataclass(frozen=True, slots=True)
class QuestObjective:
    objective_id: str
    counter_target: int = 1
    event_type: str | None = None
    action_id: str | None = None

    @property
    def manual(self) -> bool:
        return self.event_type is None and self.action_id is None

    def __post_init__(self) -> None:
        if not self.objective_id or len(self.objective_id) > 128:
            raise QuestError("invalid_quest_objective")
        if self.counter_target < 1:
            raise QuestError("invalid_objective_target")
        if self.event_type is not None and self.action_id is not None:
            raise QuestError("invalid_objective_source")


@dataclass(frozen=True, slots=True)
class QuestDefinition:
    quest_id: str
    objectives: tuple[QuestObjective, ...]
    rewards: tuple[Mapping[str, Any], ...] = ()
    deadline_ms: int | None = None

    def __post_init__(self) -> None:
        if not self.quest_id or len(self.quest_id) > 128:
            raise QuestError("invalid_quest_id")
        if not self.objectives:
            raise QuestError("quest_requires_objective")
        if len({objective.objective_id for objective in self.objectives}) != len(self.objectives):
            raise QuestError("duplicate_quest_objective")
        if self.deadline_ms is not None and self.deadline_ms <= 0:
            raise QuestError("invalid_quest_deadline")


@dataclass(frozen=True, slots=True)
class QuestInstance:
    quest_id: str
    status: str
    definition_digest: str
    started_at: datetime
    deadline: datetime | None
    progress: Mapping[str, int]
    completed_objectives: frozenset[str]
    claimed_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "quest_id": self.quest_id,
            "status": self.status,
            "definition_digest": self.definition_digest,
            "started_at": self.started_at.isoformat().replace("+00:00", "Z"),
            "deadline": self.deadline.isoformat().replace("+00:00", "Z") if self.deadline else None,
            "progress": dict(self.progress),
            "completed_objectives": sorted(self.completed_objectives),
            "claimed_at": self.claimed_at.isoformat().replace("+00:00", "Z")
            if self.claimed_at
            else None,
        }


def _event_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value or "")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _from_epoch(milliseconds: int, base: datetime) -> datetime:
    from datetime import timedelta

    return base + timedelta(milliseconds=milliseconds)


class InMemoryQuestRepository:
    """Thread-safe quest adapter; production persistence uses Mongo transactions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._instances: dict[tuple[str, str, str], dict[str, QuestInstance]] = {}
        self._idempotency: dict[tuple[str, str, str, str, str], tuple[str, Any]] = {}
        self._seen_counters: set[tuple[str, str, str, str]] = set()
        self._events: list[dict[str, Any]] = []

    @staticmethod
    def _key(scope: PlayerStateScope) -> tuple[str, str, str]:
        return (scope.studio_id, scope.game_id, scope.player_id)

    def _emit(
        self,
        event_type: str,
        quest_id: str,
        logical_now: datetime,
        payload: Mapping[str, Any],
    ) -> str:
        event_id = new_uuid7()
        self._events.append(
            {
                "event_id": event_id,
                "type": event_type,
                "quest_id": quest_id,
                "occurred_at": logical_now.isoformat().replace("+00:00", "Z"),
                **dict(payload),
            }
        )
        return event_id

    def start(
        self,
        scope: PlayerStateScope,
        definition: QuestDefinition,
        *,
        idempotency_key: str,
        logical_now: datetime,
        definition_digest: str,
        requirements_met: bool,
        actor_id: str = "",
    ) -> QuestInstance:
        if not idempotency_key or not actor_id or not definition_digest:
            raise QuestError("quest_action_scope_required")
        if not requirements_met:
            raise QuestError("quest_requirements_not_met")
        fingerprint = hashlib.sha256(
            f"{definition.quest_id}\0start\0{definition_digest}".encode()
        ).hexdigest()
        identity = (
            scope.studio_id,
            scope.game_id,
            scope.player_id,
            definition.quest_id,
            idempotency_key,
        )
        with self._lock:
            previous = self._idempotency.get(identity)
            if previous is not None:
                if previous[0] != fingerprint:
                    raise QuestError("idempotency_conflict")
                return previous[1]  # type: ignore[no-any-return]
            key = self._key(scope)
            existing = self._instances.get(key, {}).get(definition.quest_id)
            if existing is not None and existing.status in {"active", "claimed"}:
                raise QuestError("quest_already_active")
            deadline = (
                _from_epoch(definition.deadline_ms, logical_now)
                if definition.deadline_ms is not None
                else None
            )
            instance = QuestInstance(
                definition.quest_id,
                "active",
                definition_digest,
                logical_now,
                deadline,
                {objective.objective_id: 0 for objective in definition.objectives},
                frozenset(),
            )
            self._instances.setdefault(key, {})[definition.quest_id] = instance
            self._emit(
                "quest.started.v1",
                definition.quest_id,
                logical_now,
                {"definition_digest": definition_digest},
            )
            self._idempotency[identity] = (fingerprint, instance)
            return instance

    def apply_event(
        self,
        scope: PlayerStateScope,
        event: Mapping[str, Any],
        *,
        definitions: Mapping[str, QuestDefinition],
        logical_now: datetime,
    ) -> tuple[str, ...]:
        """Advance subscribed counters for one domain event, in delivery order."""
        event_id = str(event.get("event_id", ""))
        event_type = str(event.get("type", ""))
        if not event_id:
            raise QuestError("quest_event_envelope_invalid")
        if "action_id" in event:
            return self.apply_action(scope, event, definitions=definitions, logical_now=logical_now)
        if not event_type:
            raise QuestError("quest_event_envelope_invalid")
        with self._lock:
            key = self._key(scope)
            updated: list[str] = []
            for quest_id, instance in sorted(self._instances.get(key, {}).items()):
                if instance.status != "active":
                    continue
                definition = definitions.get(quest_id)
                if definition is None:
                    raise QuestError("quest_definition_missing")
                self._expire_if_due(scope, quest_id, instance, logical_now)
                instance = self._instances[key][quest_id]
                if instance.status != "active":
                    continue
                for objective in definition.objectives:
                    if objective.event_type != event_type:
                        continue
                    counter_key = (key[0], quest_id, objective.objective_id, event_id)
                    if counter_key in self._seen_counters:
                        continue
                    self._seen_counters.add(counter_key)
                    instance = self._advance(scope, definition, instance, objective, 1, logical_now)
                    updated.append(quest_id)
                    break
            return tuple(updated)

    def apply_action(
        self,
        scope: PlayerStateScope,
        event: Mapping[str, Any],
        *,
        definitions: Mapping[str, QuestDefinition],
        logical_now: datetime,
    ) -> tuple[str, ...]:
        action_id = str(event.get("action_id", ""))
        event_id = str(event.get("event_id", ""))
        if not action_id or not event_id:
            raise QuestError("quest_event_envelope_invalid")
        with self._lock:
            key = self._key(scope)
            updated: list[str] = []
            for quest_id, instance in sorted(self._instances.get(key, {}).items()):
                if instance.status != "active":
                    continue
                definition = definitions.get(quest_id)
                if definition is None:
                    raise QuestError("quest_definition_missing")
                self._expire_if_due(scope, quest_id, instance, logical_now)
                instance = self._instances[key][quest_id]
                if instance.status != "active":
                    continue
                for objective in definition.objectives:
                    if objective.action_id != action_id:
                        continue
                    counter_key = (key[0], quest_id, objective.objective_id, event_id)
                    if counter_key in self._seen_counters:
                        continue
                    self._seen_counters.add(counter_key)
                    instance = self._advance(scope, definition, instance, objective, 1, logical_now)
                    updated.append(quest_id)
                    break
            return tuple(updated)

    def complete_objective(
        self,
        scope: PlayerStateScope,
        definitions: Mapping[str, QuestDefinition],
        quest_id: str,
        objective_id: str,
        *,
        idempotency_key: str,
        logical_now: datetime,
        definition_digest: str,
        actor_id: str = "",
    ) -> QuestInstance:
        if not idempotency_key or not actor_id:
            raise QuestError("quest_action_scope_required")
        definition = definitions.get(quest_id)
        if definition is None:
            raise QuestError("unknown_quest")
        objective = next(
            (item for item in definition.objectives if item.objective_id == objective_id), None
        )
        if objective is None:
            raise QuestError("unknown_quest_objective")
        fingerprint = hashlib.sha256(
            f"{quest_id}\0{objective_id}\0complete\0{definition_digest}".encode()
        ).hexdigest()
        identity = (
            scope.studio_id,
            scope.game_id,
            scope.player_id,
            f"{quest_id}:{objective_id}",
            idempotency_key,
        )
        with self._lock:
            previous = self._idempotency.get(identity)
            if previous is not None:
                if previous[0] != fingerprint:
                    raise QuestError("idempotency_conflict")
                return previous[1]  # type: ignore[no-any-return]
            key = self._key(scope)
            instance = self._instances.get(key, {}).get(quest_id)
            if instance is None or instance.status not in {"active", "completed"}:
                raise QuestError("quest_not_active")
            if instance.definition_digest != definition_digest:
                raise QuestError("quest_definition_pin_conflict")
            self._expire_if_due(scope, quest_id, instance, logical_now)
            instance = self._instances[key][quest_id]
            if instance.status == "expired":
                raise QuestError("quest_expired")
            if objective_id in instance.completed_objectives:
                raise QuestError("quest_objective_already_completed")
            instance = self._advance(
                scope, definition, instance, objective, objective.counter_target, logical_now
            )
            self._idempotency[identity] = (fingerprint, instance)
            return instance

    def _advance(
        self,
        scope: PlayerStateScope,
        definition: QuestDefinition,
        instance: QuestInstance,
        objective: QuestObjective,
        amount: int,
        logical_now: datetime,
    ) -> QuestInstance:
        progress = dict(instance.progress)
        progress[objective.objective_id] = min(
            progress.get(objective.objective_id, 0) + amount, objective.counter_target
        )
        completed = set(instance.completed_objectives)
        if progress[objective.objective_id] >= objective.counter_target:
            completed.add(objective.objective_id)
            self._emit(
                "quest.objective_completed.v1",
                definition.quest_id,
                logical_now,
                {
                    "objective_id": objective.objective_id,
                    "definition_digest": instance.definition_digest,
                },
            )
        updated = replace(instance, progress=progress, completed_objectives=frozenset(completed))
        if len(completed) == len(definition.objectives) and instance.status != "completed":
            updated = replace(updated, status="completed")
            self._emit(
                "quest.completed.v1",
                definition.quest_id,
                logical_now,
                {"definition_digest": instance.definition_digest},
            )
        self._instances[self._key(scope)][definition.quest_id] = updated
        return updated

    def _expire_if_due(
        self,
        scope: PlayerStateScope,
        quest_id: str,
        instance: QuestInstance,
        logical_now: datetime,
    ) -> None:
        if instance.status == "active" and instance.deadline is not None:
            if logical_now >= instance.deadline:
                expired = replace(instance, status="expired")
                self._instances[self._key(scope)][quest_id] = expired
                self._emit(
                    "quest.expired.v1", quest_id, logical_now, {"deadline": instance.deadline}
                )

    def claim(
        self,
        scope: PlayerStateScope,
        definitions: Mapping[str, QuestDefinition],
        quest_id: str,
        *,
        idempotency_key: str,
        logical_now: datetime,
        reward_granter: Callable[[Mapping[str, Any]], Any] | None = None,
        actor_id: str = "",
    ) -> QuestInstance:
        if not idempotency_key or not actor_id:
            raise QuestError("quest_action_scope_required")
        definition = definitions.get(quest_id)
        if definition is None:
            raise QuestError("unknown_quest")
        fingerprint = hashlib.sha256(f"{quest_id}\0claim".encode()).hexdigest()
        identity = (
            scope.studio_id,
            scope.game_id,
            scope.player_id,
            f"{quest_id}:claim",
            idempotency_key,
        )
        with self._lock:
            previous = self._idempotency.get(identity)
            if previous is not None:
                if previous[0] != fingerprint:
                    raise QuestError("idempotency_conflict")
                return previous[1]  # type: ignore[no-any-return]
            key = self._key(scope)
            instance = self._instances.get(key, {}).get(quest_id)
            if instance is None:
                raise QuestError("quest_not_active")
            self._expire_if_due(scope, quest_id, instance, logical_now)
            instance = self._instances[key][quest_id]
            if instance.status == "claimed":
                raise QuestError("quest_already_claimed")
            if instance.status == "expired":
                raise QuestError("quest_expired")
            if instance.status != "completed":
                raise QuestError("quest_not_completed")
            if reward_granter is not None:
                reward_granter({"rewards": tuple(definition.rewards), "quest_id": quest_id})
            claimed = replace(instance, status="claimed", claimed_at=logical_now)
            self._instances[key][quest_id] = claimed
            self._emit(
                "quest.claimed.v1",
                quest_id,
                logical_now,
                {"definition_digest": instance.definition_digest},
            )
            self._idempotency[identity] = (fingerprint, claimed)
            return claimed

    def projection(self, scope: PlayerStateScope) -> dict[str, Any]:
        with self._lock:
            instances = self._instances.get(self._key(scope), {})
            return {quest_id: instances[quest_id].as_dict() for quest_id in sorted(instances)}

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)


def quest_projection_from_events(
    events: Iterable[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Rebuild quest instance projections from the ordered quest event stream."""
    projections: dict[str, dict[str, Any]] = {}
    for event in events:
        quest_id = str(event.get("quest_id", ""))
        if not quest_id:
            continue
        event_type = str(event.get("type", ""))
        occurred_at = _event_time(event.get("occurred_at"))
        projection = projections.setdefault(
            quest_id,
            {
                "quest_id": quest_id,
                "status": "active",
                "definition_digest": "",
                "progress": {},
                "completed_objectives": [],
            },
        )
        if event_type == "quest.started.v1":
            projection["status"] = "active"
            projection["definition_digest"] = str(event.get("definition_digest", ""))
            projection["started_at"] = occurred_at.isoformat().replace("+00:00", "Z")
        elif event_type == "quest.objective_completed.v1":
            objective_id = str(event.get("objective_id", ""))
            completed = projection["completed_objectives"]
            if objective_id and objective_id not in completed:
                completed.append(objective_id)
        elif event_type == "quest.completed.v1":
            projection["status"] = "completed"
        elif event_type == "quest.claimed.v1":
            projection["status"] = "claimed"
        elif event_type == "quest.expired.v1":
            projection["status"] = "expired"
    return projections
