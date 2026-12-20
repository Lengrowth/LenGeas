"""Authenticated Phase 08 LiveOps and asset routes over injected services."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.domain.assets import AssetError
from packages.domain.liveops import LiveOpsError, LiveOpsObject
from packages.domain.localization import LocalizationError, build_catalog

TrustedIdentity = Callable[[], Awaitable[tuple[Any, Any]]]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LiveOpsCreate(StrictModel):
    object_type: str
    name: str = Field(min_length=1, max_length=128)
    start_at: datetime
    end_at: datetime
    end_behavior: str
    payload: dict[str, Any] = Field(default_factory=dict)


class KillRequest(StrictModel):
    reason: str = Field(min_length=1, max_length=512)


class AssetUploadRequest(StrictModel):
    asset_type: str
    filename: str
    sha256: str = Field(min_length=64, max_length=64)
    size: int = Field(ge=0)
    license: dict[str, Any]


class AssetUploadBody(StrictModel):
    content_base64: str


class CatalogCreate(StrictModel):
    locale: str
    messages: dict[str, str]


def create_liveops_router(
    liveops: Any,
    assets: Any,
    localization: Any,
    trusted_identity: TrustedIdentity,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    async def identity() -> tuple[Any, Any]:
        try:
            return await trusted_identity()
        except Exception as error:
            raise HTTPException(401, detail={"code": "authentication_required"}) from error

    def _actor(who: tuple[Any, Any]) -> str:
        principal = who[0]
        return getattr(principal, "actor_id", "") or "unknown-actor"

    @router.post("/studios/{studio_id}/games/{game_id}/liveops", status_code=201)
    async def create_liveops_object(
        studio_id: str,
        game_id: str,
        body: LiveOpsCreate,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        del studio_id
        from packages.domain.ids import new_uuid7

        item = LiveOpsObject(
            object_id=new_uuid7(),
            game_id=game_id,
            object_type=body.object_type,
            name=body.name,
            start_at=body.start_at,
            end_at=body.end_at,
            end_behavior=body.end_behavior,
            version=1,
            created_by=_actor(who),
            payload=body.payload,
        )
        try:
            created = liveops.create(item)
        except LiveOpsError as error:
            raise HTTPException(422, detail={"code": str(error)}) from error
        return {"object_id": created.object_id, "object_type": created.object_type}

    @router.post("/studios/{studio_id}/games/{game_id}/liveops/{object_id}/kill")
    async def kill_liveops_object(
        studio_id: str,
        game_id: str,
        object_id: str,
        body: KillRequest,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        try:
            killed = liveops.kill(object_id, actor=_actor(who), reason=body.reason)
        except LiveOpsError as error:
            raise HTTPException(
                404 if "not_found" in str(error) else 422, detail={"code": str(error)}
            ) from error
        return {"object_id": killed.object_id, "killed": killed.killed}

    @router.get("/studios/{studio_id}/games/{game_id}/liveops/calendar")
    async def read_calendar(
        studio_id: str,
        game_id: str,
        start_at: datetime,
        end_at: datetime,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        rows = liveops.calendar(game_id, window_start=start_at, window_end=end_at)
        return {"entries": list(rows)}

    @router.post("/studios/{studio_id}/games/{game_id}/assets", status_code=201)
    async def request_asset_upload(
        studio_id: str,
        game_id: str,
        body: AssetUploadRequest,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        try:
            asset = assets.request_upload(
                studio_id=studio_id,
                game_id=game_id,
                asset_type=body.asset_type,
                filename=body.filename,
                sha256=body.sha256,
                size=body.size,
                license=body.license,
                requested_by=_actor(who),
            )
        except AssetError as error:
            raise HTTPException(422, detail={"code": str(error)}) from error
        return {
            "asset_id": asset.asset_id,
            "upload_url": f"r2://quarantine/{studio_id}/{game_id}/{asset.sha256}",
            "expires_at": datetime.now(UTC).isoformat(),
        }

    @router.post("/studios/{studio_id}/games/{game_id}/assets/{asset_id}/upload")
    async def upload_asset(
        studio_id: str,
        game_id: str,
        asset_id: str,
        body: AssetUploadBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        import base64

        payload = base64.b64decode(body.content_base64, validate=True)
        try:
            asset = assets.upload(asset_id, payload)
        except AssetError as error:
            raise HTTPException(422, detail={"code": str(error)}) from error
        return {"asset_id": asset.asset_id, "status": asset.status}

    @router.post("/studios/{studio_id}/games/{game_id}/assets/{asset_id}/scan")
    async def scan_asset(
        studio_id: str,
        game_id: str,
        asset_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        try:
            asset = assets.scan(asset_id)
        except AssetError as error:
            code = str(error)
            raise HTTPException(
                409 if "scan_rejected" in code else 422, detail={"code": code}
            ) from error
        return {"asset_id": asset.asset_id, "status": asset.status}

    @router.post("/studios/{studio_id}/games/{game_id}/assets/{asset_id}/publish")
    async def publish_asset(
        studio_id: str,
        game_id: str,
        asset_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        try:
            asset = assets.publish(asset_id)
        except AssetError as error:
            raise HTTPException(422, detail={"code": str(error)}) from error
        return {"asset_id": asset.asset_id, "published_url": asset.published_url}

    @router.post("/studios/{studio_id}/games/{game_id}/assets/{asset_id}/revoke")
    async def revoke_asset(
        studio_id: str,
        game_id: str,
        asset_id: str,
        body: KillRequest,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        try:
            asset = assets.revoke(asset_id, reason=body.reason)
        except AssetError as error:
            raise HTTPException(422, detail={"code": str(error)}) from error
        return {"asset_id": asset.asset_id, "status": asset.status}

    @router.post("/studios/{studio_id}/games/{game_id}/localization/catalogs", status_code=201)
    async def add_catalog(
        studio_id: str,
        game_id: str,
        body: CatalogCreate,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        try:
            catalog = build_catalog(game_id, body.locale, body.messages)
            stored = localization.add_catalog(catalog)
        except LocalizationError as error:
            raise HTTPException(422, detail={"code": str(error)}) from error
        return {"locale": stored.locale, "digest": stored.digest}

    @router.get("/studios/{studio_id}/games/{game_id}/localization")
    async def resolve_messages(
        studio_id: str,
        game_id: str,
        locale: str,
        keys: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        resolved = localization.resolve(game_id, locale, [key for key in keys.split(",") if key])
        return cast(Mapping[str, Any], {"messages": dict(resolved)})

    return router
