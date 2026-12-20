"""Authenticated Phase 09 save, sync, and quarantine routes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.domain.offline_progress import OfflineProgressError
from packages.domain.saves import SaveError
from packages.domain.sync import SyncError
from packages.domain.sync_security import QuarantineError

TrustedIdentity = Callable[[], Awaitable[tuple[Any, Any]]]

CONFLICT_CODES = frozenset(
    {
        "state_digest_mismatch",
        "device_sequence_stale",
        "checkpoint_pointer_conflict",
        "journal_sequence_not_monotonic",
        "quarantine_already_resolved",
    }
)
NOT_FOUND_CODES = frozenset(
    {"checkpoint_not_found", "quarantine_not_found", "prior_checkpoint_not_found"}
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CheckpointCreate(StrictModel):
    game_version: int = Field(ge=1)
    definition_digest: str = Field(min_length=8, max_length=128)
    engine_version: str = Field(min_length=1, max_length=32)
    save_schema_version: int = Field(ge=1)
    module_state_versions: dict[str, int] = Field(default_factory=dict)
    state_version: int = Field(ge=1)
    state: dict[str, Any]
    logical_last_active_at: datetime
    prior_checkpoint_id: str | None = None


class SyncBody(StrictModel):
    checkpoint_id: str = Field(min_length=1, max_length=64)
    state_version: int = Field(ge=1)
    state_digest: str = Field(min_length=64, max_length=64)
    device_sequence: int = Field(ge=0)
    journal_blob: str = Field(min_length=1)
    definition_digest: str = Field(min_length=8, max_length=128)
    engine_version: str = Field(min_length=1, max_length=32)
    save_schema_version: int = Field(ge=1)


class QuarantineResolve(StrictModel):
    resolution: str = Field(min_length=1, max_length=512)


def _status(code: str) -> int:
    if code in NOT_FOUND_CODES:
        return 404
    if code in CONFLICT_CODES:
        return 409
    return 422


def create_sync_router(
    save_repository: Any,
    sync_service: Any,
    offline_evaluator: Any,
    quarantine_service: Any,
    migration_registry: Any,
    trusted_identity: TrustedIdentity,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/games/{game_id}/players/{player_id}")

    async def identity() -> tuple[Any, Any]:
        try:
            return await trusted_identity()
        except Exception as error:
            raise HTTPException(401, detail={"code": "authentication_required"}) from error

    def scope(who: tuple[Any, Any], game_id: str, player_id: str) -> tuple[str, str, str]:
        principal = who[0]
        studio_id = str(getattr(principal, "studio_id", ""))
        return (studio_id, game_id, player_id)

    @router.post("/saves/checkpoints", status_code=201)
    async def create_checkpoint(
        game_id: str,
        player_id: str,
        body: CheckpointCreate,
        device_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_id, _, _ = scope(who, game_id, player_id)
        envelope = _envelope(studio_id, game_id, player_id, device_id, body)
        try:
            response = save_repository.commit_checkpoint(
                envelope, prior_checkpoint_id=body.prior_checkpoint_id
            )
        except SaveError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {
            "checkpoint_id": response.checkpoint_id,
            "state_version": response.state_version,
            "state_digest": response.state_digest,
        }

    @router.get("/saves/checkpoints/{checkpoint_id}")
    async def read_checkpoint(
        game_id: str,
        player_id: str,
        checkpoint_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        try:
            checkpoint = save_repository.read_checkpoint(checkpoint_id)
        except SaveError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {
            "checkpoint_id": checkpoint.checkpoint_id,
            "state_digest": checkpoint.state_digest,
            "state_version": checkpoint.envelope.state_version,
        }

    @router.post("/saves/sync/preview")
    async def sync_preview(
        game_id: str,
        player_id: str,
        body: SyncBody,
        device_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        return await _sync(body, game_id, player_id, device_id, who, commit=False)

    @router.post("/saves/sync/commit", status_code=201)
    async def sync_commit(
        game_id: str,
        player_id: str,
        body: SyncBody,
        device_id: str,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        return await _sync(
            body, game_id, player_id, device_id, who, commit=True, key=idempotency_key
        )

    async def _sync(
        body: SyncBody,
        game_id: str,
        player_id: str,
        device_id: str,
        who: tuple[Any, Any],
        *,
        commit: bool,
        key: str = "",
    ) -> Mapping[str, Any]:
        import base64
        import binascii

        studio_id, _, _ = scope(who, game_id, player_id)
        try:
            blob = base64.b64decode(body.journal_blob, validate=True)
        except (binascii.Error, ValueError) as error:
            raise HTTPException(422, detail={"code": "journal_encoding_invalid"}) from error
        request = _sync_request(studio_id, game_id, player_id, device_id, body, blob)
        try:
            if commit:
                response = sync_service.commit(request, idempotency_key=key)
            else:
                response = sync_service.preview(request)
        except SyncError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return cast(
            Mapping[str, Any],
            {
                "accepted_sequence": response.accepted_sequence,
                "checkpoint_id": response.new_checkpoint_id,
                "state_version": response.state_version,
                "state_digest": response.state_digest,
                "state_patch": dict(response.state_patch),
                "rejected_actions": list(response.rejected_actions),
                "migration_required": response.migration_required,
                "quarantine_reference": response.quarantine_reference,
                "support_reference": response.support_reference,
                "server_time": response.server_time.isoformat().replace("+00:00", "Z"),
                "status": response.status,
            },
        )

    @router.post("/saves/offline-progress")
    async def offline_progress(
        game_id: str,
        player_id: str,
        device_id: str,
        body: dict[str, Any],
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        from datetime import timedelta

        generators = body.get("generators") or {}
        last_active = body.get("last_active_at")
        requested = body.get("requested_until")
        if not isinstance(last_active, str) or not isinstance(requested, str):
            raise HTTPException(422, detail={"code": "offline_window_required"})
        cap = body.get("definition_cap_days")

        def parse(value: str) -> datetime:
            text = value.replace("Z", "+00:00")
            return datetime.fromisoformat(text)

        try:
            result = offline_evaluator(
                generators={str(k): int(v) for k, v in generators.items()},
                last_active_at=parse(last_active),
                now=parse(requested),
                definition_cap_days=int(cap) if cap is not None else None,
            )
        except (OfflineProgressError, ValueError) as error:
            raise HTTPException(422, detail={"code": str(error)}) from error
        del timedelta
        return {
            "credited_microseconds": result.credited_microseconds,
            "clock_shift_microseconds": result.clock_shift_microseconds,
            "clamped": result.clamped,
            "generated": dict(result.generated),
            "receipt_digest": result.receipt_digest,
        }

    @router.post("/saves/quarantine/{reference}/resolve")
    async def resolve_quarantine(
        game_id: str,
        player_id: str,
        reference: str,
        body: QuarantineResolve,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        try:
            resolved = quarantine_service.resolve(reference, resolution=body.resolution)
        except QuarantineError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"reference": resolved.reference, "status": resolved.status}

    @router.get("/saves/quarantine")
    async def list_quarantine(
        game_id: str,
        player_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        records = quarantine_service.records(player_id)
        return {
            "records": [
                {
                    "reference": record.reference,
                    "status": record.status,
                    "signals": list(record.signals),
                    "support_reference": record.support_reference,
                }
                for record in records
            ]
        }

    return router


def _envelope(
    studio_id: str, game_id: str, player_id: str, device_id: str, body: CheckpointCreate
) -> Any:
    from packages.domain.saves import SaveEnvelope

    return SaveEnvelope(
        studio_id,
        game_id,
        player_id,
        device_id,
        body.game_version,
        body.definition_digest,
        body.engine_version,
        body.save_schema_version,
        body.module_state_versions,
        body.state_version,
        body.state,
        body.logical_last_active_at,
        datetime.now(UTC),
    )


def _sync_request(
    studio_id: str,
    game_id: str,
    player_id: str,
    device_id: str,
    body: SyncBody,
    blob: bytes,
) -> Any:
    from packages.domain.sync import SyncRequest

    return SyncRequest(
        studio_id,
        game_id,
        player_id,
        device_id,
        body.checkpoint_id,
        body.state_version,
        body.state_digest,
        body.device_sequence,
        blob,
        body.definition_digest,
        body.engine_version,
        body.save_schema_version,
    )
