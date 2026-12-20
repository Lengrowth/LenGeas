"""MongoDB timer records and stable firing-key idempotency."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from packages.domain.timers import (
    STATUS_CANCELLED,
    STATUS_SCHEDULED,
    CatchUpPolicy,
    TimerError,
    TimerRecord,
)


def _document(record: TimerRecord) -> dict[str, Any]:
    return {
        "timer_id": record.timer_id,
        "studio_id": record.studio_id,
        "game_id": record.game_id,
        "player_id": record.player_id,
        "action_id": record.action_id,
        "due_at": record.due_at,
        "created_at": record.created_at,
        "status": record.status,
        "recurrence_ms": record.recurrence_ms,
        "catch_up": (
            {
                "max_elapsed_ms": record.catch_up.max_elapsed_ms,
                "max_firings": record.catch_up.max_firings,
                "aggregate": record.catch_up.aggregate,
            }
            if record.catch_up is not None
            else None
        ),
        "payload": dict(record.payload) if record.payload else None,
    }


def _record(document: dict[str, Any]) -> TimerRecord:
    catch_up_raw = document.get("catch_up")
    catch_up = (
        CatchUpPolicy(
            int(catch_up_raw["max_elapsed_ms"]),
            int(catch_up_raw["max_firings"]),
            bool(catch_up_raw.get("aggregate", False)),
        )
        if catch_up_raw
        else None
    )
    return TimerRecord(
        str(document["timer_id"]),
        str(document["studio_id"]),
        str(document["game_id"]),
        str(document["player_id"]),
        str(document["action_id"]),
        document["due_at"],
        document["created_at"],
        str(document.get("status", STATUS_SCHEDULED)),
        document.get("recurrence_ms"),
        catch_up,
        document.get("payload") or None,
    )


class MongoTimerStore:
    """Timers in `timers`; stable firing keys in `timer_fired_keys`."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.timers = database.timers
        self.fired_keys = database.timer_fired_keys

    async def ensure_indexes(self) -> None:
        await self.timers.create_index("timer_id", unique=True, name="uq_timer")
        await self.timers.create_index(
            [("game_id", 1), ("due_at", 1), ("status", 1)],
            name="timer_partition_scan",
        )
        await self.fired_keys.create_index("firing_key", unique=True, name="uq_timer_firing")

    async def schedule(self, record: TimerRecord) -> None:
        existing = await self.timers.find_one({"timer_id": record.timer_id})
        if existing is not None:
            raise TimerError("timer_already_scheduled")
        await self.timers.insert_one(_document(record))

    async def due(self, *, now: datetime, limit: int) -> tuple[TimerRecord, ...]:
        found: list[TimerRecord] = []
        async for document in (
            self.timers.find({"status": STATUS_SCHEDULED, "due_at": {"$lte": now}})
            .sort([("due_at", 1), ("timer_id", 1)])
            .limit(limit)
        ):
            found.append(_record(document))
        return tuple(found)

    async def mark_fired(
        self, timer_id: str, *, now: datetime, next_due_at: datetime | None
    ) -> None:
        del now
        update: dict[str, Any] = {"status": "fired"}
        if next_due_at is not None:
            update = {"status": STATUS_SCHEDULED, "due_at": next_due_at}
        result = await self.timers.update_one(
            {"timer_id": timer_id, "status": {"$ne": STATUS_CANCELLED}},
            {"$set": update},
        )
        if result.modified_count != 1:
            raise TimerError("timer_cancelled")

    async def cancel(self, timer_id: str, *, now: datetime, reason: str) -> None:
        del now
        result = await self.timers.update_one(
            {"timer_id": timer_id, "status": {"$ne": STATUS_CANCELLED}},
            {"$set": {"status": STATUS_CANCELLED, "cancellation_reason": reason}},
        )
        if result.modified_count != 1:
            raise TimerError("timer_already_cancelled")

    async def record(self, timer_id: str) -> TimerRecord | None:
        document = await self.timers.find_one({"timer_id": timer_id})
        return _record(document) if document is not None else None

    async def reschedule(self, timer_id: str, due_at: datetime) -> None:
        result = await self.timers.update_one(
            {"timer_id": timer_id, "status": {"$ne": STATUS_CANCELLED}},
            {"$set": {"due_at": due_at, "status": STATUS_SCHEDULED}},
        )
        if result.modified_count != 1:
            raise TimerError("timer_cancelled")
