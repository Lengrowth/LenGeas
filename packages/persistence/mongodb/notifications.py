"""MongoDB adapters for notifications: inbox, preferences, and audit."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from packages.domain.notifications.service import InboxMessage, PlayerPreferences


class MongoInboxRepository:
    """Inbox messages in `notification_inbox`, scoped by player."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.inbox = database.notification_inbox

    async def ensure_indexes(self) -> None:
        await self.inbox.create_index("message_id", unique=True, name="uq_inbox_message")
        await self.inbox.create_index(
            [("player_id", 1), ("created_at", -1)], name="inbox_player_time"
        )

    async def deliver(
        self,
        player_id: str,
        title: str,
        body: str,
        reward_action_id: str | None,
        now: datetime,
    ) -> InboxMessage:
        from packages.domain.ids import new_uuid7

        message = InboxMessage(new_uuid7(), player_id, title, body, reward_action_id, now)
        await self.inbox.insert_one(
            {
                "message_id": message.message_id,
                "player_id": player_id,
                "title": title,
                "body": body,
                "reward_action_id": reward_action_id,
                "created_at": now,
                "read_at": None,
                "claimed_at": None,
            }
        )
        return message

    async def mark_read(self, message_id: str, player_id: str, *, now: datetime) -> InboxMessage:
        document = await self.inbox.find_one_and_update(
            {"message_id": message_id, "player_id": player_id},
            {"$set": {"read_at": now}},
        )
        if document is None:
            raise LookupError(message_id)
        return self._message(document)

    async def claim(
        self,
        message_id: str,
        player_id: str,
        *,
        now: datetime,
        claim_handler: Any,
    ) -> InboxMessage:
        document = await self.inbox.find_one_and_update(
            {"message_id": message_id, "player_id": player_id, "claimed_at": None},
            {"$set": {"claimed_at": now}},
        )
        if document is None:
            existing = await self.inbox.find_one({"message_id": message_id, "player_id": player_id})
            if existing is None:
                raise LookupError(message_id)
            return self._message(existing)  # idempotent claim: same receipt
        message = self._message(document)
        claim_handler(message)
        return message

    async def messages(self, player_id: str) -> tuple[InboxMessage, ...]:
        found: list[InboxMessage] = []
        async for document in self.inbox.find({"player_id": player_id}).sort("created_at", 1):
            found.append(self._message(document))
        return tuple(found)

    @staticmethod
    def _message(document: dict[str, Any]) -> InboxMessage:
        return InboxMessage(
            str(document["message_id"]),
            str(document["player_id"]),
            str(document["title"]),
            str(document["body"]),
            document.get("reward_action_id"),
            document["created_at"],
            document.get("read_at"),
            document.get("claimed_at"),
        )


class MongoPreferenceRepository:
    """Player notification preferences in `notification_preferences`."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.preferences = database.notification_preferences

    async def ensure_indexes(self) -> None:
        await self.preferences.create_index("player_id", unique=True, name="uq_preference_player")

    async def save(self, preferences: PlayerPreferences) -> None:
        await self.preferences.update_one(
            {"player_id": preferences.player_id},
            {
                "$set": {
                    "channel_opt_out": sorted(preferences.channel_opt_out),
                    "quiet_start": preferences.quiet_start.isoformat()
                    if preferences.quiet_start
                    else None,
                    "quiet_end": preferences.quiet_end.isoformat()
                    if preferences.quiet_end
                    else None,
                    "marketing_consent": preferences.marketing_consent,
                    "timezone_offset_minutes": preferences.timezone_offset_minutes,
                }
            },
            upsert=True,
        )


class MongoNotificationAuditRepository:
    """Notification audit trail in `notification_audit`."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.audit = database.notification_audit

    async def ensure_indexes(self) -> None:
        await self.audit.create_index(
            [("action", 1), ("occurred_at", -1)], name="notification_audit_action_time"
        )

    async def record(self, action: str, detail: dict[str, Any], *, now: datetime) -> None:
        await self.audit.insert_one({"action": action, "occurred_at": now, **detail})
