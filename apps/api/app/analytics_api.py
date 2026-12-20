"""Governed analytics query and export routes (Phase 10)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.domain.analytics.query import QueryError

TrustedIdentity = Callable[[], Awaitable[tuple[Any, Any]]]

NOT_FOUND_CODES = frozenset({"metric_not_registered"})


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MetricDefinition(StrictModel):
    name: str = Field(min_length=1, max_length=128)
    analytics_event: str = Field(min_length=1, max_length=128)
    aggregation: str = Field(min_length=1, max_length=16)
    field: str | None = Field(default=None, max_length=128)
    dimension: str | None = Field(default=None, max_length=128)


class QueryBody(StrictModel):
    metric: str = Field(min_length=1, max_length=128)
    start_hour: datetime
    end_hour: datetime


class ExportBody(StrictModel):
    metric: str = Field(min_length=1, max_length=128)
    start_hour: datetime
    end_hour: datetime


def _status(code: str) -> int:
    if code in NOT_FOUND_CODES:
        return 404
    return 422


def create_analytics_router(
    engine: Any,
    metrics: Any,
    trusted_identity: TrustedIdentity,
    *,
    environment: str = "development",
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/studios/{studio_id}/games/{game_id}/analytics")

    async def identity() -> tuple[Any, Any]:
        try:
            return await trusted_identity()
        except Exception as error:
            raise HTTPException(401, detail={"code": "authentication_required"}) from error

    def scope(who: tuple[Any, Any], studio_id: str, game_id: str) -> tuple[str, str]:
        principal = who[0]
        actor_studio = str(getattr(principal, "studio_id", ""))
        if actor_studio != studio_id:
            raise HTTPException(403, detail={"code": "studio_scope_mismatch"})
        return actor_studio, game_id

    def _engine_call(
        operation: str,
        who: tuple[Any, Any],
        studio_id: str,
        game_id: str,
        body: QueryBody | ExportBody,
    ) -> Mapping[str, Any]:
        from packages.domain.analytics.query import QueryRequest, QueryScope

        actor_studio, _ = scope(who, studio_id, game_id)
        request_scope = QueryScope(
            str(getattr(who[0], "actor_id", "") or "actor"),
            actor_studio,
            game_id,
            environment,
        )
        try:
            if operation == "export":
                export = engine.export(
                    request_scope,
                    QueryRequest(body.metric, body.start_hour, body.end_hour),
                )
                return {
                    "export_id": export.export_id,
                    "metric": export.metric,
                    "object_keys": list(export.object_keys),
                    "digest": export.digest,
                    "created_at": export.created_at,
                }
            result = engine.run(
                request_scope,
                QueryRequest(body.metric, body.start_hour, body.end_hour),
            )
            return {
                "metric": result.metric,
                "query_digest": result.query_digest,
                "executed_at": result.executed_at,
                "partitions_scanned": list(result.partitions_scanned),
                "cohorts": [
                    {
                        "dimension_value": cohort.dimension_value,
                        "value": cohort.value,
                        "cohort_size": cohort.cohort_size,
                        "suppressed": cohort.suppressed,
                    }
                    for cohort in result.cohorts
                ],
            }
        except QueryError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error

    @router.post("/query")
    async def run_query(
        studio_id: str,
        game_id: str,
        body: QueryBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        return _engine_call("query", who, studio_id, game_id, body)

    @router.post("/export", status_code=202)
    async def export_result(
        studio_id: str,
        game_id: str,
        body: ExportBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        return _engine_call("export", who, studio_id, game_id, body)

    @router.get("/metrics")
    async def list_metrics(
        studio_id: str,
        game_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        registered = metrics.names(studio_id)
        return {"metrics": registered}

    @router.post("/metrics", status_code=201)
    async def register_metric(
        studio_id: str,
        game_id: str,
        body: MetricDefinition,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        from packages.domain.analytics.query import SavedMetric

        scope(who, studio_id, game_id)
        try:
            saved = SavedMetric(
                body.name,
                body.analytics_event,
                body.aggregation,
                body.field,
                body.dimension,
            )
        except QueryError as error:
            raise HTTPException(422, detail={"code": str(error)}) from error
        metrics.register(studio_id, saved)
        return {"name": saved.name, "analytics_event": saved.analytics_event}

    return router
