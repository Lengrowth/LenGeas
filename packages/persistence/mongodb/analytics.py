"""MongoDB adapters for saved analytics metrics and query audit records."""

from __future__ import annotations

from typing import Any

from packages.domain.analytics.query import SavedMetric


class MongoMetricRegistry:
    """Saved metrics in `analytics_metrics`, scoped by studio."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.metrics = database.analytics_metrics

    async def ensure_indexes(self) -> None:
        await self.metrics.create_index(
            [("studio_id", 1), ("name", 1)], unique=True, name="uq_studio_metric"
        )

    async def register(self, studio_id: str, metric: SavedMetric) -> None:
        await self.metrics.update_one(
            {"studio_id": studio_id, "name": metric.name},
            {
                "$set": {
                    "studio_id": studio_id,
                    "name": metric.name,
                    "analytics_event": metric.analytics_event,
                    "aggregation": metric.aggregation,
                    "field": metric.field,
                    "dimension": metric.dimension,
                }
            },
            upsert=True,
        )

    async def metric(self, studio_id: str, name: str) -> SavedMetric | None:
        document = await self.metrics.find_one({"studio_id": studio_id, "name": name})
        if document is None:
            return None
        return SavedMetric(
            str(document["name"]),
            str(document["analytics_event"]),
            str(document["aggregation"]),
            document.get("field"),
            document.get("dimension"),
        )

    async def names(self, studio_id: str) -> list[dict[str, str | None]]:
        found: list[dict[str, str | None]] = []
        async for document in self.metrics.find({"studio_id": studio_id}).sort("name", 1):
            found.append(
                {
                    "name": str(document["name"]),
                    "analytics_event": str(document["analytics_event"]),
                    "aggregation": str(document["aggregation"]),
                    "field": document.get("field"),
                    "dimension": document.get("dimension"),
                }
            )
        return found


class MongoQueryAudit:
    """Governed-query audit trail in `analytics_query_audit`."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.audit = database.analytics_query_audit

    async def ensure_indexes(self) -> None:
        await self.audit.create_index(
            [("studio_id", 1), ("executed_at", -1)], name="analytics_audit_studio_time"
        )

    async def record(self, entry: dict[str, Any]) -> None:
        await self.audit.insert_one(dict(entry))

    async def entries(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        async for document in self.audit.find().sort("executed_at", 1):
            document.pop("_id", None)
            found.append(document)
        return found
