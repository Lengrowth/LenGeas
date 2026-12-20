"""MongoDB consumer group offset store for the event projector."""

from __future__ import annotations

from typing import Any


class MongoConsumerOffsets:
    """Committed consumer offsets in `consumer_offsets`."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.offsets = database.consumer_offsets

    async def ensure_indexes(self) -> None:
        await self.offsets.create_index(
            [("consumer", 1), ("topic", 1), ("partition", 1)],
            unique=True,
            name="uq_consumer_offset",
        )

    async def commit(self, consumer: str, topic: str, partition: int, offset: int) -> None:
        await self.offsets.update_one(
            {"consumer": consumer, "topic": topic, "partition": partition},
            {
                "$set": {"offset": offset},
                "$setOnInsert": {"consumer": consumer, "topic": topic, "partition": partition},
            },
            upsert=True,
        )

    async def offset(self, consumer: str, topic: str, partition: int) -> int | None:
        document = await self.offsets.find_one(
            {"consumer": consumer, "topic": topic, "partition": partition}
        )
        return int(document["offset"]) if document is not None else None
