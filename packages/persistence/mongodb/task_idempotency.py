"""MongoDB task idempotency records for Celery handlers."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from packages.domain.ids import new_uuid7
from packages.domain.tasks import COMPLETED, RESERVED, TaskError, TaskReservation


class MongoTaskIdempotencyStore:
    """Task reservation records in `task_idempotency`."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.records = database.task_idempotency

    async def ensure_indexes(self) -> None:
        await self.records.create_index(
            [("task_name", 1), ("idempotency_key", 1)],
            unique=True,
            name="uq_task_idempotency",
        )

    async def reserve(
        self, task_name: str, idempotency_key: str, *, now: datetime, lease_seconds: int
    ) -> TaskReservation:
        existing = await self.records.find_one(
            {"task_name": task_name, "idempotency_key": idempotency_key}
        )
        if existing is not None:
            if existing.get("status") == COMPLETED:
                return TaskReservation(
                    str(existing["attempt_id"]),
                    task_name,
                    idempotency_key,
                    COMPLETED,
                    existing.get("lease_expires_at") or now,
                    existing.get("result"),
                    int(existing.get("attempts", 0)),
                    False,
                )
            expires = existing.get("lease_expires_at")
            if expires is not None and expires > now:
                return TaskReservation(
                    str(existing["attempt_id"]),
                    task_name,
                    idempotency_key,
                    RESERVED,
                    expires,
                    None,
                    int(existing.get("attempts", 0)),
                    False,
                )
        attempt_id = new_uuid7()
        expires_at = now + timedelta(seconds=lease_seconds)
        attempts = int(existing.get("attempts", 0)) + 1 if existing is not None else 0
        await self.records.update_one(
            {"task_name": task_name, "idempotency_key": idempotency_key},
            {
                "$set": {
                    "status": RESERVED,
                    "attempt_id": attempt_id,
                    "lease_expires_at": expires_at,
                    "attempts": attempts,
                }
            },
            upsert=True,
        )
        return TaskReservation(
            attempt_id, task_name, idempotency_key, RESERVED, expires_at, None, attempts, True
        )

    async def complete(
        self,
        task_name: str,
        idempotency_key: str,
        attempt_id: str,
        result: Any,
        *,
        now: datetime,
    ) -> None:
        del now
        update = await self.records.update_one(
            {
                "task_name": task_name,
                "idempotency_key": idempotency_key,
                "attempt_id": attempt_id,
            },
            {"$set": {"status": COMPLETED, "result": result}},
        )
        if update.modified_count != 1:
            raise TaskError("task_reservation_not_held")

    async def abandon(
        self, task_name: str, idempotency_key: str, attempt_id: str, *, now: datetime
    ) -> None:
        update = await self.records.update_one(
            {
                "task_name": task_name,
                "idempotency_key": idempotency_key,
                "attempt_id": attempt_id,
            },
            {"$set": {"status": "abandoned", "lease_expires_at": now}},
        )
        if update.modified_count != 1:
            raise TaskError("task_reservation_not_held")

    async def reservation(self, task_name: str, idempotency_key: str) -> TaskReservation | None:
        document = await self.records.find_one(
            {"task_name": task_name, "idempotency_key": idempotency_key}
        )
        if document is None:
            return None
        return TaskReservation(
            str(document["attempt_id"]),
            task_name,
            idempotency_key,
            str(document.get("status", RESERVED)),
            document.get("lease_expires_at")
            or document.get("updated_at")
            or document["_id"].generation_time,  # noqa: E501
            document.get("result"),
            int(document.get("attempts", 0)),
            False,
        )
