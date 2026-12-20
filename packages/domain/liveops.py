"""LiveOps schedules: events, seasons, offers, calendars, and kill switches."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7

LIVEOPS_TYPES = frozenset({"live_event", "season", "offer", "quest_schedule", "content_activation"})
END_BEHAVIORS = frozenset({"stop", "grace_complete", "extend", "archive"})


class LiveOpsError(ValueError):
    """A LiveOps object violated its window, overlap, or lifecycle contract."""


@dataclass(frozen=True, slots=True)
class LiveOpsObject:
    """One versioned LiveOps schedule with UTC windows and end behavior."""

    object_id: str
    game_id: str
    object_type: str
    name: str
    start_at: datetime
    end_at: datetime
    end_behavior: str
    version: int
    created_by: str
    enabled: bool = True
    killed: bool = False
    payload: Mapping[str, Any] = frozenset()  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.object_type not in LIVEOPS_TYPES:
            raise LiveOpsError("invalid_liveops_type")
        if self.end_behavior not in END_BEHAVIORS:
            raise LiveOpsError("invalid_end_behavior")
        if not self.object_id or not self.game_id or not self.name:
            raise LiveOpsError("liveops_scope_required")
        if self.version < 1:
            raise LiveOpsError("liveops_version_invalid")
        if self.start_at >= self.end_at:
            raise LiveOpsError("liveops_window_invalid")
        object.__setattr__(self, "payload", dict(self.payload))


def _overlap(first: LiveOpsObject, second: LiveOpsObject, *, same_type: bool) -> bool:
    disjoint = first.end_at <= second.start_at or second.end_at <= first.start_at
    if disjoint:
        return False
    return True


class InMemoryLiveOpsService:
    """Schedules with preflight overlap checks, closure, kill, and calendars."""

    def __init__(self, *, allow_cross_type_overlap: bool = True) -> None:
        self._allow_cross = allow_cross_type_overlap
        self._lock = threading.RLock()
        self._objects: dict[str, LiveOpsObject] = {}
        self._events: list[dict[str, Any]] = []

    def _emit(
        self,
        event_type: str,
        item: LiveOpsObject,
        now: datetime,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        self._events.append(
            {
                "event_id": new_uuid7(),
                "type": event_type,
                "game_id": item.game_id,
                "object_id": item.object_id,
                "object_type": item.object_type,
                "occurred_at": now,
                **{key: value for key, value in (extra or {}).items() if value is not None},
            }
        )

    def create(
        self,
        item: LiveOpsObject,
        *,
        now: datetime | None = None,
    ) -> LiveOpsObject:
        clock = now or datetime.now(UTC)
        with self._lock:
            if item.object_id in self._objects:
                raise LiveOpsError("liveops_object_exists")
            for existing in self._objects.values():
                if existing.game_id != item.game_id or existing.killed:
                    continue
                same_type = existing.object_type == item.object_type
                if (
                    same_type
                    and existing.name == item.name
                    and _overlap(existing, item, same_type=True)
                ):
                    raise LiveOpsError("liveops_overlap_detected")
                if not self._allow_cross and _overlap(existing, item, same_type=same_type):
                    raise LiveOpsError("liveops_overlap_detected")
            self._objects[item.object_id] = item
            self._emit("liveops.created.v1", item, clock)
            return item

    def kill(
        self,
        object_id: str,
        *,
        actor: str,
        reason: str,
        now: datetime | None = None,
    ) -> LiveOpsObject:
        clock = now or datetime.now(UTC)
        if not reason:
            raise LiveOpsError("kill_reason_required")
        with self._lock:
            item = self._objects.get(object_id)
            if item is None:
                raise LiveOpsError("liveops_object_not_found")
            if item.killed:
                return item
            updated = replace(item, killed=True, enabled=False)
            self._objects[object_id] = updated
            self._emit("liveops.killed.v1", updated, clock, {"reason": reason, "actor": actor})
            return updated

    def close_due(self, now: datetime | None = None) -> tuple[LiveOpsObject, ...]:
        """Apply each object's declared end behavior once its window closes."""
        clock = now or datetime.now(UTC)
        closed: list[LiveOpsObject] = []
        with self._lock:
            for key, item in list(self._objects.items()):
                if item.killed or clock < item.end_at:
                    continue
                if item.end_behavior == "stop":
                    updated = replace(item, enabled=False)
                elif item.end_behavior == "grace_complete":
                    updated = replace(item, enabled=False)
                elif item.end_behavior == "extend":
                    duration = item.end_at - item.start_at
                    updated = replace(item, end_at=item.end_at + duration)
                else:
                    updated = replace(item, enabled=False)
                self._objects[key] = updated
                self._emit("liveops.closed.v1", updated, clock, {"end_behavior": item.end_behavior})
                closed.append(updated)
        return tuple(closed)

    def active(
        self,
        game_id: str,
        *,
        object_type: str | None = None,
        now: datetime | None = None,
    ) -> tuple[LiveOpsObject, ...]:
        clock = now or datetime.now(UTC)
        with self._lock:
            return tuple(
                sorted(
                    (
                        item
                        for item in self._objects.values()
                        if item.game_id == game_id
                        and item.enabled
                        and not item.killed
                        and item.start_at <= clock < item.end_at
                        and (object_type is None or item.object_type == object_type)
                    ),
                    key=lambda item: (item.start_at, item.object_id),
                )
            )

    def calendar(
        self,
        game_id: str,
        *,
        window_start: datetime,
        window_end: datetime,
        now: datetime | None = None,
    ) -> tuple[Mapping[str, Any], ...]:
        """Projection of objects intersecting a calendar window for planning."""
        clock = now or datetime.now(UTC)
        with self._lock:
            rows = []
            for item in sorted(
                (item for item in self._objects.values() if item.game_id == game_id),
                key=lambda item: (item.start_at, item.object_id),
            ):
                if item.end_at <= window_start or item.start_at >= window_end:
                    continue
                rows.append(
                    {
                        "object_id": item.object_id,
                        "object_type": item.object_type,
                        "name": item.name,
                        "start_at": item.start_at.isoformat().replace("+00:00", "Z"),
                        "end_at": item.end_at.isoformat().replace("+00:00", "Z"),
                        "state": _state(item, clock),
                    }
                )
            return tuple(rows)

    def objects(self) -> tuple[LiveOpsObject, ...]:
        with self._lock:
            return tuple(self._objects.values())

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)


def _state(item: LiveOpsObject, clock: datetime) -> str:
    if item.killed:
        return "killed"
    if clock < item.start_at:
        return "scheduled"
    if clock >= item.end_at:
        return "ended"
    return "active"
