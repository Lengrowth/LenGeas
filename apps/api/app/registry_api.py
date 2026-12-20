"""Authenticated Phase 08 registry and publishing routes over injected services."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.domain.definition_migration import MigrationError
from packages.domain.publishing import PublishingError
from packages.domain.registry import ActorRef, RegistryError
from packages.domain.remote_config import RemoteConfigError

TrustedIdentity = Callable[[], Awaitable[tuple[Any, Any]]]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftCreate(StrictModel):
    studio_id: str = Field(min_length=1, max_length=128)
    bundle: dict[str, Any]


class DraftPatch(StrictModel):
    patch: dict[str, Any]


class VersionCreate(StrictModel):
    schema_digest: str = Field(min_length=8, max_length=128)
    engine_range: str = Field(min_length=1, max_length=32)
    module_locks: list[dict[str, str]] = Field(default_factory=list)
    localization_digests: dict[str, str] = Field(default_factory=dict)


class OperationCreate(StrictModel):
    channel: str
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=512)
    emergency: bool = False


class ApprovalCreate(StrictModel):
    reason: str = Field(min_length=1, max_length=512)


class ModulePublish(StrictModel):
    module_id: str
    version: str
    digest: str
    engine_range: str
    signature: str


class ModuleRevoke(StrictModel):
    version: str
    reason: str = Field(min_length=1, max_length=512)


class MigrationRequest(StrictModel):
    target_version: int = Field(ge=1)
    current_save_schema: int = Field(ge=1)
    current_engine: str
    reason: str = Field(min_length=1, max_length=512)


class OverrideCreate(StrictModel):
    field: str
    value: Any
    cohort: str
    reason: str = Field(min_length=1, max_length=512)
    approved_by: str = Field(min_length=1, max_length=128)
    start_at: datetime
    end_at: datetime


CONFLICT = frozenset(
    {
        "definition_version_immutable",
        "definition_version_exists",
        "module_release_exists",
        "module_release_already_revoked",
        "catalog_digest_conflict",
        "draft_already_frozen",
        "draft_frozen",
        "liveops_object_exists",
    }
)
NOT_FOUND = frozenset(
    {
        "draft_not_found",
        "definition_version_not_found",
        "module_release_not_found",
        "operation_not_found",
        "release_report_not_found",
        "asset_not_found",
    }
)


def _status(code: str) -> int:
    if code in NOT_FOUND:
        return 404
    if code in CONFLICT:
        return 409
    if code in {"approval_not_human", "operation_failed", "approval_expired", "stage_hook_missing"}:
        return 409
    if code in {"liveops_overlap_detected", "asset_scan_rejected"}:
        return 409
    return 422


def create_registry_router(
    registry: Any,
    modules: Any,
    publishing: Any,
    migration: Any,
    remote_config: Any,
    trusted_identity: TrustedIdentity,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    async def identity() -> tuple[Any, Any]:
        try:
            return await trusted_identity()
        except Exception as error:
            raise HTTPException(401, detail={"code": "authentication_required"}) from error

    def actor_of(who: tuple[Any, Any]) -> ActorRef:
        principal = who[0]
        kind = getattr(principal, "kind", None)
        kind_value = getattr(kind, "value", str(kind or ""))
        return ActorRef(
            getattr(principal, "actor_id", "") or "unknown-actor",
            "ai_agent" if kind_value == "ai_agent" else "account",
        )

    @router.post("/studios/{studio_id}/games/{game_id}/definitions/drafts", status_code=201)
    async def create_draft(
        studio_id: str,
        game_id: str,
        body: DraftCreate,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        draft = registry.create_draft(
            game_id, studio_id, body.bundle, actor, reason="api draft create", now=datetime.now(UTC)
        )
        return {"draft_id": draft.draft_id, "frozen": draft.frozen}

    @router.patch("/studios/{studio_id}/games/{game_id}/definitions/drafts/{draft_id}")
    async def patch_draft(
        studio_id: str,
        game_id: str,
        draft_id: str,
        body: DraftPatch,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            updated = registry.patch_draft(
                draft_id,
                body.patch,
                actor,
                reason="api draft patch",
                now=datetime.now(UTC),
            )
        except RegistryError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"draft_id": updated.draft_id, "frozen": updated.frozen}

    @router.post("/studios/{studio_id}/games/{game_id}/definitions/drafts/{draft_id}/freeze")
    async def freeze_draft(
        studio_id: str,
        game_id: str,
        draft_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            frozen = registry.freeze_draft(
                draft_id, actor, reason="api draft freeze", now=datetime.now(UTC)
            )
        except RegistryError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"draft_id": frozen.draft_id, "bundle_digest": frozen.frozen_digest}

    @router.post(
        "/studios/{studio_id}/games/{game_id}/definitions/drafts/{draft_id}/versions",
        status_code=201,
    )
    async def create_version(
        studio_id: str,
        game_id: str,
        draft_id: str,
        body: VersionCreate,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        from packages.domain.registry import ModuleLock

        actor = actor_of(who)
        try:
            version = registry.create_version(
                draft_id,
                schema_digest=body.schema_digest,
                engine_range=body.engine_range,
                module_locks=tuple(
                    ModuleLock(lock["module_id"], lock["version"], lock["digest"])
                    for lock in body.module_locks
                ),
                localization_digests=body.localization_digests,
                actor=actor,
                reason="api version create",
                now=datetime.now(UTC),
            )
        except RegistryError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"version": version.version, "status": version.status}

    @router.get("/studios/{studio_id}/games/{game_id}/definitions/{version}")
    async def read_version(
        studio_id: str,
        game_id: str,
        version: int,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        try:
            found = registry.read_version(game_id, version)
        except RegistryError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return cast(
            Mapping[str, Any],
            {
                "version": found.version,
                "status": found.status,
                "bundle_digest": found.bundle_digest,
                "schema_digest": found.schema_digest,
                "engine_range": found.engine_range,
                "parent_version": found.parent_version,
            },
        )

    @router.post("/studios/{studio_id}/games/{game_id}/definitions/{version}/transition/{target}")
    async def transition_version(
        studio_id: str,
        game_id: str,
        version: int,
        target: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            updated = registry.transition_version(
                game_id, version, target, actor, reason="api transition", now=datetime.now(UTC)
            )
        except RegistryError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"version": updated.version, "status": updated.status}

    @router.get("/studios/{studio_id}/games/{game_id}/channels/{channel}")
    async def read_channel(
        studio_id: str,
        game_id: str,
        channel: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        state = registry.read_channel(game_id, channel)
        return {"channel": state.channel, "current_version": state.current_version}

    @router.post("/studios/{studio_id}/modules", status_code=201)
    async def publish_module(
        studio_id: str,
        body: ModulePublish,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        from packages.domain.registry import ModuleRelease

        actor = actor_of(who)
        try:
            release = modules.publish(
                ModuleRelease(
                    body.module_id,
                    body.version,
                    body.digest,
                    body.engine_range,
                    body.signature,
                    datetime.now(UTC),
                ),
                actor,
                reason="api module publish",
                now=datetime.now(UTC),
            )
        except RegistryError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"module_id": release.module_id, "version": release.version}

    @router.post("/studios/{studio_id}/modules/{module_id}/revoke")
    async def revoke_module(
        studio_id: str,
        module_id: str,
        body: ModuleRevoke,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            release = modules.revoke(
                module_id,
                body.version,
                actor,
                reason=body.reason,
                now=datetime.now(UTC),
            )
        except RegistryError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"module_id": release.module_id, "revoked": release.revoked}

    @router.post("/studios/{studio_id}/games/{game_id}/publishing/operations", status_code=201)
    async def create_operation(
        studio_id: str,
        game_id: str,
        body: OperationCreate,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            operation = publishing.create_operation(
                game_id,
                body.channel,
                body.version,
                actor,
                reason=body.reason,
                emergency=body.emergency,
            )
        except PublishingError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"operation_id": operation.operation_id, "status": operation.status}

    @router.post(
        "/studios/{studio_id}/games/{game_id}/publishing/operations/{operation_id}/advance"
    )
    async def advance_operation(
        studio_id: str,
        game_id: str,
        operation_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            operation = publishing.advance(operation_id, actor)
        except PublishingError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {
            "operation_id": operation.operation_id,
            "status": operation.status,
            "failure_code": operation.failure_code,
        }

    @router.post("/studios/{studio_id}/games/{game_id}/publishing/operations/{operation_id}/resume")
    async def resume_operation(
        studio_id: str,
        game_id: str,
        operation_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            operation = publishing.resume(operation_id, actor)
        except PublishingError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"operation_id": operation.operation_id, "status": operation.status}

    @router.post(
        "/studios/{studio_id}/games/{game_id}/publishing/operations/{operation_id}/approve"
    )
    async def approve_operation(
        studio_id: str,
        game_id: str,
        operation_id: str,
        body: ApprovalCreate,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            operation = publishing.record_approval(operation_id, actor, reason=body.reason)
        except PublishingError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"operation_id": operation.operation_id, "approved": operation.approval is not None}

    @router.post(
        "/studios/{studio_id}/games/{game_id}/players/{player_id}/migrations", status_code=201
    )
    async def migrate_player(
        studio_id: str,
        game_id: str,
        player_id: str,
        body: MigrationRequest,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            result = migration.migrate_player(
                game_id,
                player_id,
                body.target_version,
                current_save_schema=body.current_save_schema,
                current_engine=body.current_engine,
                actor=actor,
                reason=body.reason,
            )
        except MigrationError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {
            "player_id": result.player_id,
            "status": result.status,
            "from_version": result.from_version,
            "to_version": result.to_version,
            "detail": result.detail,
        }

    @router.get("/studios/{studio_id}/games/{game_id}/remote-config")
    async def read_overrides(
        studio_id: str,
        game_id: str,
        cohort: str = "all",
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        return cast(Mapping[str, Any], remote_config.resolve(game_id, cohort))

    @router.post("/studios/{studio_id}/games/{game_id}/remote-config", status_code=201)
    async def create_override(
        studio_id: str,
        game_id: str,
        body: OverrideCreate,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor = actor_of(who)
        try:
            override = remote_config.create_override(
                game_id,
                body.field,
                body.value,
                cohort=body.cohort,
                owner=actor.actor_id,
                reason=body.reason,
                approved_by=body.approved_by,
                start_at=body.start_at,
                end_at=body.end_at,
            )
        except RemoteConfigError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"override_id": override.override_id, "field": override.field}

    return router
