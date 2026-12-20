"""Achievement progress, hidden visibility, global grants, and event backfill."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.cross_game import CrossGameContract, CrossGameError, SourceEvent
from packages.domain.ids import new_uuid7
from packages.domain.player_state import PlayerStateScope

ACHIEVEMENT_SCOPES = frozenset({"game", "global"})
GLOBAL_GRANT_ACTION = "achievement.grant_global"


class AchievementError(ValueError):
    """An achievement operation violated progress, unlock, or scope rules."""


@dataclass(frozen=True, slots=True)
class AchievementDefinition:
    achievement_id: str
    progress_target: int = 1
    progress_event_type: str | None = None
    hidden: bool = False
    repeatable: bool = False
    scope: str = "game"
    rewards: tuple[Mapping[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if not self.achievement_id or len(self.achievement_id) > 128:
            raise AchievementError("invalid_achievement_id")
        if self.progress_target < 1:
            raise AchievementError("invalid_achievement_target")
        if self.scope not in ACHIEVEMENT_SCOPES:
            raise AchievementError("invalid_achievement_scope")


@dataclass(frozen=True, slots=True)
class AchievementProgress:
    achievement_id: str
    progress: int
    unlocked: bool
    unlocked_at: datetime | None
    times_unlocked: int
    definition_digest: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "achievement_id": self.achievement_id,
            "progress": self.progress,
            "unlocked": self.unlocked,
            "unlocked_at": self.unlocked_at.isoformat().replace("+00:00", "Z")
            if self.unlocked_at
            else None,
            "times_unlocked": self.times_unlocked,
        }


def _event_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value or "")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class InMemoryAchievementRepository:
    """Thread-safe achievement adapter; production persistence uses Mongo transactions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._progress: dict[tuple[str, str, str], dict[str, AchievementProgress]] = {}
        self._idempotency: dict[
            tuple[str, str, str, str, str], tuple[str, AchievementProgress]
        ] = {}
        self._seen_events: set[tuple[str, str, str, str, str]] = set()
        self._events: list[dict[str, Any]] = []

    @staticmethod
    def _key(scope: PlayerStateScope) -> tuple[str, str, str]:
        return (scope.studio_id, scope.game_id, scope.player_id)

    def _emit(
        self,
        event_type: str,
        achievement_id: str,
        logical_now: datetime,
        payload: Mapping[str, Any],
    ) -> str:
        event_id = new_uuid7()
        self._events.append(
            {
                "event_id": event_id,
                "type": event_type,
                "achievement_id": achievement_id,
                "occurred_at": logical_now.isoformat().replace("+00:00", "Z"),
                **dict(payload),
            }
        )
        return event_id

    def _record(
        self,
        scope: PlayerStateScope,
        definition: AchievementDefinition,
        updated: AchievementProgress,
    ) -> None:
        self._progress.setdefault(self._key(scope), {})[definition.achievement_id] = updated

    def _get(
        self,
        scope: PlayerStateScope,
        definition: AchievementDefinition,
        definition_digest: str = "",
    ) -> AchievementProgress:
        return self._progress.get(self._key(scope), {}).get(
            definition.achievement_id,
            AchievementProgress(definition.achievement_id, 0, False, None, 0, definition_digest),
        )

    def track(
        self,
        scope: PlayerStateScope,
        definitions: Mapping[str, AchievementDefinition],
        event: Mapping[str, Any],
        *,
        logical_now: datetime,
        definition_digests: Mapping[str, str] | None = None,
    ) -> tuple[str, ...]:
        """Advance progress for achievements subscribed to the event's type."""
        event_id = str(event.get("event_id", ""))
        event_type = str(event.get("type", ""))
        if not event_id or not event_type:
            raise AchievementError("achievement_event_envelope_invalid")
        digests = definition_digests or {}
        with self._lock:
            updated: list[str] = []
            for achievement_id, definition in sorted(definitions.items()):
                if definition.progress_event_type != event_type:
                    continue
                seen_key = (*self._key(scope), achievement_id, event_id)
                if seen_key in self._seen_events:
                    continue
                self._seen_events.add(seen_key)
                current = self._get(
                    scope, definition, digests.get(achievement_id, definition.achievement_id)
                )
                if current.unlocked and not definition.repeatable:
                    continue
                progress = min(current.progress + 1, definition.progress_target)
                advanced = replace(
                    current, progress=progress, definition_digest=current.definition_digest
                )
                if progress >= definition.progress_target:
                    if current.unlocked:
                        advanced = replace(
                            advanced,
                            unlocked=True,
                            unlocked_at=current.unlocked_at,
                            times_unlocked=current.times_unlocked + 1,
                        )
                        self._emit(
                            "achievement.unlocked.v1",
                            achievement_id,
                            logical_now,
                            {"times_unlocked": advanced.times_unlocked},
                        )
                    else:
                        advanced = replace(advanced, unlocked=True, unlocked_at=logical_now)
                        self._emit(
                            "achievement.unlocked.v1",
                            achievement_id,
                            logical_now,
                            {"times_unlocked": 1},
                        )
                else:
                    self._emit(
                        "achievement.progressed.v1",
                        achievement_id,
                        logical_now,
                        {"progress": progress},
                    )
                self._record(scope, definition, advanced)
                updated.append(achievement_id)
            return tuple(updated)

    def unlock(
        self,
        scope: PlayerStateScope,
        definitions: Mapping[str, AchievementDefinition],
        achievement_id: str,
        *,
        idempotency_key: str,
        logical_now: datetime,
        requirements_met: bool,
        actor_id: str = "",
        definition_digest: str = "",
    ) -> AchievementProgress:
        if not idempotency_key or not actor_id:
            raise AchievementError("achievement_action_scope_required")
        definition = definitions.get(achievement_id)
        if definition is None:
            raise AchievementError("unknown_achievement")
        if not requirements_met:
            raise AchievementError("achievement_requirements_not_met")
        fingerprint = hashlib.sha256(f"{achievement_id}\0unlock".encode()).hexdigest()
        identity = (
            scope.studio_id,
            scope.game_id,
            scope.player_id,
            achievement_id,
            idempotency_key,
        )
        with self._lock:
            previous = self._idempotency.get(identity)
            if previous is not None:
                if previous[0] != fingerprint:
                    raise AchievementError("idempotency_conflict")
                return previous[1]
            current = self._get(scope, definition, definition_digest)
            if current.unlocked and not definition.repeatable:
                raise AchievementError("achievement_already_unlocked")
            updated = replace(
                current,
                progress=definition.progress_target,
                unlocked=True,
                unlocked_at=logical_now,
                times_unlocked=current.times_unlocked + 1,
            )
            self._record(scope, definition, updated)
            self._emit(
                "achievement.unlocked.v1",
                achievement_id,
                logical_now,
                {"times_unlocked": updated.times_unlocked},
            )
            self._idempotency[identity] = (fingerprint, updated)
            return updated

    def grant_global(
        self,
        scope: PlayerStateScope,
        definitions: Mapping[str, AchievementDefinition],
        achievement_id: str,
        *,
        cross_game: Any,
        contract: CrossGameContract,
        source_event: SourceEvent,
        logical_now: datetime,
        actor_id: str = "",
    ) -> AchievementProgress:
        """Unlock a global achievement in a target game through approved delivery only."""
        definition = definitions.get(achievement_id)
        if definition is None:
            raise AchievementError("unknown_achievement")
        if definition.scope != "global":
            raise AchievementError("achievement_scope_not_global")
        if contract.target_action_id != GLOBAL_GRANT_ACTION:
            raise AchievementError("cross_game_target_action_invalid")
        if contract.target_game_id != scope.game_id:
            raise AchievementError("cross_game_target_game_invalid")
        state: dict[str, AchievementProgress | None] = {"result": None}

        def target_action(game_id: str, action_id: str, payload: Mapping[str, Any]) -> bool:
            if action_id != GLOBAL_GRANT_ACTION:
                raise AchievementError("cross_game_target_action_invalid")
            if str(payload.get("achievement_id", "")) != achievement_id:
                raise AchievementError("cross_game_payload_invalid")
            granted = self.unlock(
                scope,
                definitions,
                achievement_id,
                idempotency_key=f"global:{contract.contract_id}:{source_event.event_id}",
                logical_now=logical_now,
                requirements_met=True,
                actor_id=actor_id or f"cross-game:{contract.contract_id}",
                definition_digest=str(payload.get("definition_digest", "")),
            )
            state["result"] = granted
            return True

        try:
            cross_game.deliver(
                contract.contract_id,
                source_event,
                scope.player_id,
                target_action=target_action,
            )
        except CrossGameError as error:
            raise AchievementError(f"cross_game_delivery_failed:{error}") from error
        result = state["result"]
        if result is None:
            raise AchievementError("cross_game_delivery_did_not_unlock")
        return result

    def projection(
        self,
        scope: PlayerStateScope,
        definitions: Mapping[str, AchievementDefinition],
    ) -> dict[str, Any]:
        """Project visible progress; locked hidden achievements are never disclosed."""
        with self._lock:
            stored = self._progress.get(self._key(scope), {})
            visible: dict[str, Any] = {}
            hidden_unlocked = 0
            for achievement_id in sorted(definitions):
                definition = definitions[achievement_id]
                progress = stored.get(achievement_id)
                if progress is None:
                    if definition.hidden:
                        continue
                    visible[achievement_id] = AchievementProgress(
                        achievement_id, 0, False, None, 0
                    ).as_dict()
                    continue
                if definition.hidden and not progress.unlocked:
                    continue
                if definition.hidden and progress.unlocked:
                    hidden_unlocked += 1
                visible[achievement_id] = progress.as_dict()
            return {"achievements": visible, "hidden_unlocked": hidden_unlocked}

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)


def achievement_backfill(
    definitions: Mapping[str, AchievementDefinition],
    events: Iterable[Mapping[str, Any]],
    *,
    definition_digests: Mapping[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Recompute achievement progress and unlock state from the event history."""
    digests = definition_digests or {}
    progress: dict[str, dict[str, Any]] = {}
    for achievement_id, _definition in definitions.items():
        progress[achievement_id] = AchievementProgress(
            achievement_id,
            0,
            False,
            None,
            0,
            digests.get(achievement_id, ""),
        ).as_dict()
    for event in events:
        achievement_id = str(event.get("achievement_id", ""))
        if achievement_id not in progress:
            continue
        event_type = str(event.get("type", ""))
        record = progress[achievement_id]
        if event_type == "achievement.progressed.v1":
            record["progress"] = max(record["progress"], int(event.get("progress", 0)))
        elif event_type == "achievement.unlocked.v1":
            record["unlocked"] = True
            record["progress"] = definitions[achievement_id].progress_target
            record["times_unlocked"] = int(event.get("times_unlocked", 1))
            if record["unlocked_at"] is None:
                record["unlocked_at"] = event.get("occurred_at")
    return progress
