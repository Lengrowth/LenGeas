"""MongoDB outbox repository over the documented collections."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from packages.domain.outbox import (
    STATUS_DEAD_LETTER,
    STATUS_DELIVERED,
    STATUS_PENDING,
    STATUS_RETRYING,
    BrokerDelivery,
    OutboxError,
    OutboxEvent,
    OutboxLease,
)


def _document(event: OutboxEvent, *, created_at: datetime) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "event_type": event.event_type,
        "domain": event.domain,
        "occurred_at": event.occurred_at,
        "producer": event.producer,
        "studio_id": event.studio_id,
        "game_id": event.game_id,
        "player_id": event.player_id,
        "match_id": event.match_id,
        "subject_id": event.subject_id,
        "definition_digest": event.definition_digest,
        "correlation_id": event.correlation_id,
        "causation_id": event.causation_id,
        "traceparent": event.traceparent,
        "partition_key": (
            event.match_id if event.match_id is not None else f"{event.game_id}:{event.player_id}"
        ),
        "payload": dict(event.payload),
        "status": STATUS_PENDING,
        "attempts": 0,
        "lease_token": None,
        "lease_expires_at": None,
        "next_retry_at": None,
        "delivery": None,
        "last_reason": "",
        "created_at": created_at,
        "updated_at": created_at,
    }


def _event_from(document: dict[str, Any]) -> OutboxEvent:
    return OutboxEvent(
        document["event_id"],
        document["event_type"],
        document["occurred_at"],
        document["producer"],
        document["studio_id"],
        document["game_id"],
        document["player_id"],
        document["definition_digest"],
        document["correlation_id"],
        document["payload"],
        causation_id=document["causation_id"],
        traceparent=document["traceparent"],
        match_id=document["match_id"],
        subject_id=document["subject_id"],
    )


class MongoOutboxRepository:
    """Outbox records in `outbox_events`; dead letters stay terminal documents."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.outbox = database.outbox_events

    async def ensure_indexes(self) -> None:
        await self.outbox.create_index("event_id", unique=True, name="uq_outbox_event")
        await self.outbox.create_index(
            [("status", 1), ("created_at", 1)], name="outbox_status_time"
        )
        await self.outbox.create_index(
            [("status", 1), ("lease_expires_at", 1)], name="outbox_lease_expiry"
        )

    async def append(self, event: OutboxEvent, *, created_at: datetime) -> bool:
        result = await self.outbox.update_one(
            {"event_id": event.event_id},
            {"$setOnInsert": _document(event, created_at=created_at)},
            upsert=True,
        )
        if result.upserted_id is not None:
            return True
        existing = await self.outbox.find_one({"event_id": event.event_id})
        if existing is None or existing.get("status") not in {
            STATUS_PENDING,
            STATUS_RETRYING,
        }:
            raise OutboxError("outbox_append_conflict")
        return False

    async def lease_pending(
        self, *, now: datetime, limit: int, lease_seconds: int
    ) -> list[OutboxLease]:
        from packages.domain.ids import new_uuid7

        leased: list[OutboxLease] = []
        seen: set[str] = set()
        for _ in range(limit):
            candidate = await self.outbox.find_one(
                {
                    "status": {"$in": [STATUS_PENDING, STATUS_RETRYING]},
                    "$or": [
                        {"lease_expires_at": None},
                        {"lease_expires_at": {"$lte": now}},
                    ],
                    "event_id": {"$nin": sorted(seen)},
                },
                sort=[("created_at", 1), ("event_id", 1)],
            )
            if candidate is None:
                break
            if candidate.get("next_retry_at") is not None and candidate["next_retry_at"] > now:
                seen.add(candidate["event_id"])
                continue
            token = new_uuid7()
            expires_at = now + timedelta(seconds=lease_seconds)
            result = await self.outbox.update_one(
                {
                    "event_id": candidate["event_id"],
                    "status": {"$in": [STATUS_PENDING, STATUS_RETRYING]},
                    "$or": [
                        {"lease_expires_at": None},
                        {"lease_expires_at": {"$lte": now}},
                    ],
                },
                {"$set": {"lease_token": token, "lease_expires_at": expires_at}},
            )
            if result.modified_count != 1:
                seen.add(candidate["event_id"])
                continue
            seen.add(candidate["event_id"])
            leased.append(
                OutboxLease(
                    _event_from(candidate),
                    token,
                    expires_at,
                    int(candidate.get("attempts", 0)),
                    str(candidate.get("status", STATUS_PENDING)),
                )
            )
        return leased

    async def _held(self, event_id: str, lease_token: str, now: datetime) -> None:
        document = await self.outbox.find_one({"event_id": event_id})
        if document is None:
            raise OutboxError("event_not_found")
        if document.get("lease_token") != lease_token:
            raise OutboxError("lease_not_held")
        if document.get("lease_expires_at") is None or document["lease_expires_at"] <= now:
            raise OutboxError("lease_expired")

    async def complete(
        self, event_id: str, *, lease_token: str, delivery: BrokerDelivery, now: datetime
    ) -> None:
        await self._held(event_id, lease_token, now)
        result = await self.outbox.update_one(
            {"event_id": event_id, "lease_token": lease_token},
            {
                "$set": {
                    "status": STATUS_DELIVERED,
                    "delivery": {
                        "topic": delivery.topic,
                        "partition": delivery.partition,
                        "offset": delivery.offset,
                        "sequence": delivery.sequence,
                        "producer_id": delivery.producer_id,
                        "key": delivery.key,
                        "deduplicated": delivery.deduplicated,
                    },
                    "lease_token": None,
                    "lease_expires_at": None,
                    "next_retry_at": None,
                    "updated_at": now,
                }
            },
        )
        if result.modified_count != 1:
            raise OutboxError("lease_not_held")

    async def record_failure(
        self,
        event_id: str,
        *,
        lease_token: str,
        reason: str,
        now: datetime,
        next_retry_at: datetime,
    ) -> int:
        await self._held(event_id, lease_token, now)
        result = await self.outbox.find_one_and_update(
            {"event_id": event_id, "lease_token": lease_token},
            {
                "$set": {
                    "status": STATUS_RETRYING,
                    "last_reason": reason,
                    "updated_at": now,
                    "next_retry_at": next_retry_at,
                    "lease_token": None,
                    "lease_expires_at": None,
                },
                "$inc": {"attempts": 1},
            },
        )
        if result is None:
            raise OutboxError("lease_not_held")
        return int(result.get("attempts", 0)) + 1

    async def release(self, event_id: str, *, lease_token: str, now: datetime) -> None:
        result = await self.outbox.update_one(
            {"event_id": event_id, "lease_token": lease_token},
            {"$set": {"lease_token": None, "lease_expires_at": None, "updated_at": now}},
        )
        if result.modified_count != 1:
            raise OutboxError("lease_not_held")

    async def dead_letter(
        self, event_id: str, *, lease_token: str, reason: str, now: datetime
    ) -> None:
        await self._held(event_id, lease_token, now)
        result = await self.outbox.update_one(
            {"event_id": event_id, "lease_token": lease_token},
            {
                "$set": {
                    "status": STATUS_DEAD_LETTER,
                    "last_reason": reason,
                    "updated_at": now,
                    "lease_token": None,
                    "lease_expires_at": None,
                    "next_retry_at": None,
                }
            },
        )
        if result.modified_count != 1:
            raise OutboxError("lease_not_held")

    async def counts(self, *, now: datetime, stall_seconds: int) -> dict[str, int]:
        counts: dict[str, int] = {
            STATUS_PENDING: 0,
            STATUS_RETRYING: 0,
            STATUS_DELIVERED: 0,
            STATUS_DEAD_LETTER: 0,
        }
        pipeline: list[dict[str, Any]] = [
            {"$group": {"_id": "$status", "total": {"$sum": 1}}},
        ]
        async for group in self.outbox.aggregate(pipeline):
            counts[str(group["_id"])] = int(group["total"])
        stalled = 0
        cutoff = now - timedelta(seconds=stall_seconds)
        stalled_pipeline: list[dict[str, Any]] = [
            {
                "$match": {
                    "status": {"$in": [STATUS_PENDING, STATUS_RETRYING]},
                    "created_at": {"$lte": cutoff},
                }
            },
            {"$count": "stalled"},
        ]
        async for group in self.outbox.aggregate(stalled_pipeline):
            stalled = int(group["stalled"])
        counts["stalled"] = stalled
        return counts

    async def stalled(self, *, now: datetime, threshold_seconds: int) -> tuple[OutboxEvent, ...]:
        cutoff = now - timedelta(seconds=threshold_seconds)
        events: list[OutboxEvent] = []
        async for document in self.outbox.find(
            {"status": {"$in": [STATUS_PENDING, STATUS_RETRYING]}, "created_at": {"$lte": cutoff}}
        ):
            events.append(_event_from(document))
        return tuple(events)

    async def record(self, event_id: str) -> OutboxLease | None:
        document = await self.outbox.find_one({"event_id": event_id})
        if document is None:
            return None
        return OutboxLease(
            _event_from(document),
            str(document.get("lease_token") or ""),
            document.get("lease_expires_at") or document["updated_at"],
            int(document.get("attempts", 0)),
            str(document.get("status", STATUS_PENDING)),
        )

    async def delivery(self, event_id: str) -> BrokerDelivery | None:
        document = await self.outbox.find_one({"event_id": event_id})
        if document is None or document.get("delivery") is None:
            return None
        stored = document["delivery"]
        return BrokerDelivery(
            str(stored["topic"]),
            int(stored["partition"]),
            int(stored["offset"]),
            int(stored["sequence"]),
            str(stored["producer_id"]),
            str(stored["key"]),
            bool(stored.get("deduplicated", False)),
        )

    async def created_at(self, event_id: str) -> datetime | None:
        document = await self.outbox.find_one({"event_id": event_id}, {"created_at": 1})
        return document.get("created_at") if document is not None else None

    async def events(self, *, status: str | None = None) -> tuple[OutboxEvent, ...]:
        query: dict[str, Any] = {"status": status} if status else {}
        found: list[OutboxEvent] = []
        async for document in self.outbox.find(query).sort([("created_at", 1), ("event_id", 1)]):
            found.append(_event_from(document))
        return tuple(found)
