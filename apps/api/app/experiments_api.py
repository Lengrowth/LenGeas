"""Authenticated Phase 11 experiment routes over the experiment service."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.domain.experiments import ExperimentError

TrustedIdentity = Callable[[], Awaitable[tuple[Any, Any]]]

NOT_FOUND_CODES = frozenset({"experiment_not_found"})
CONFLICT_CODES = frozenset(
    {
        "experiment_exists",
        "experiment_layer_conflict",
        "experiment_decision_already_recorded",
        "experiment_decision_requires_owner",
    }
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VariantBody(StrictModel):
    name: str = Field(min_length=1, max_length=64)
    weight: int = Field(ge=1)
    payload: dict[str, Any] = Field(default_factory=dict)


class GuardrailBody(StrictModel):
    metric: str = Field(min_length=1, max_length=128)
    comparator: str = Field(pattern="^(<=|>=|<|>|==)$")
    threshold: str | int | Decimal


class ExperimentCreateBody(StrictModel):
    experiment_id: str = Field(min_length=1, max_length=128)
    hypothesis: str = Field(min_length=1, max_length=1024)
    owner: str = Field(min_length=1, max_length=128)
    eligible_population: dict[str, Any] = Field(min_length=1)
    layer: str = Field(min_length=1, max_length=128)
    variants: list[VariantBody] = Field(min_length=2)
    metrics: list[str] = Field(min_length=1)
    guardrails: list[GuardrailBody] = Field(default_factory=list)
    start_at: datetime
    end_at: datetime
    minimum_sample: int = Field(ge=1)
    analysis_plan: dict[str, Any] = Field(min_length=1)
    decision_rule: dict[str, Any] = Field(min_length=1)
    schema_fields: list[str] = Field(default_factory=list)
    secret_version: int = Field(default=1, ge=1)
    exposure_window_seconds: int = Field(default=86_400, ge=1)


class ActorBody(StrictModel):
    actor: str = Field(default="service", max_length=128)


class StopBody(StrictModel):
    reason: str = Field(min_length=1, max_length=512)
    actor: str = Field(default="service", max_length=128)


class AssignBody(StrictModel):
    player_id: str = Field(min_length=1, max_length=128)
    context: dict[str, Any] = Field(default_factory=dict)
    secret_version: int | None = Field(default=None, ge=1)


class ExposureBody(StrictModel):
    player_id: str = Field(min_length=1, max_length=128)
    observed_variant: str | None = None
    observed_fields: dict[str, Any] | None = None


class OutcomeBody(StrictModel):
    player_id: str = Field(min_length=1, max_length=128)
    metric: str = Field(min_length=1, max_length=128)
    value: str | int | Decimal


class GuardrailEvaluateBody(StrictModel):
    metrics: dict[str, str | int | Decimal]


class DecisionBody(StrictModel):
    decision: dict[str, Any] | str


class RebucketBody(StrictModel):
    secret_version: int = Field(ge=1)


def _status(code: str) -> int:
    if code in NOT_FOUND_CODES:
        return 404
    if code in CONFLICT_CODES:
        return 409
    return 422


def _mapping(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], dict(value))


def create_experiments_router(
    service: Any,
    trusted_identity: TrustedIdentity,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/studios/{studio_id}/games/{game_id}/experiments")

    async def identity() -> tuple[Any, Any]:
        try:
            result: tuple[Any, Any] = await trusted_identity()
        except Exception as error:
            raise HTTPException(401, detail={"code": "authentication_required"}) from error
        return result

    def scope(who: tuple[Any, Any], studio_id: str, game_id: str) -> tuple[str, str]:
        del game_id
        principal = who[0]
        actor_studio = str(getattr(principal, "studio_id", ""))
        if actor_studio != studio_id:
            raise HTTPException(403, detail={"code": "studio_scope_mismatch"})
        return actor_studio, str(getattr(principal, "actor_id", "") or "actor")

    def actor_of(who: tuple[Any, Any]) -> Any:
        return who[0]

    def experiment_in_scope(studio_id: str, game_id: str, experiment_id: str) -> Any:
        try:
            experiment = service.experiment(experiment_id)
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if experiment.studio_id != studio_id or experiment.game_id != game_id:
            raise HTTPException(404, detail={"code": "experiment_not_found"})
        return experiment

    @router.post("", status_code=201)
    async def create_experiment(
        studio_id: str,
        game_id: str,
        body: ExperimentCreateBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor_studio, _ = scope(who, studio_id, game_id)
        from packages.domain.experiments import Experiment, Guardrail, Variant

        try:
            experiment = Experiment(
                experiment_id=body.experiment_id,
                hypothesis=body.hypothesis,
                owner=body.owner,
                studio_id=actor_studio,
                game_id=game_id,
                eligible_population=body.eligible_population,
                layer=body.layer,
                variants=tuple(
                    Variant(variant.name, variant.weight, variant.payload)
                    for variant in body.variants
                ),
                metrics=tuple(body.metrics),
                guardrails=tuple(
                    Guardrail(item.metric, item.comparator, Decimal(str(item.threshold)))
                    for item in body.guardrails
                ),
                start_at=body.start_at,
                end_at=body.end_at,
                minimum_sample=body.minimum_sample,
                analysis_plan=body.analysis_plan,
                decision_rule=body.decision_rule,
                schema_fields=tuple(body.schema_fields),
                secret_version=body.secret_version,
                exposure_window_seconds=body.exposure_window_seconds,
            )
            created = service.create(experiment)
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(created.as_dict())

    @router.get("")
    async def list_experiments(
        studio_id: str,
        game_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        return {
            "experiments": [
                experiment.as_dict()
                for experiment in service.experiments()
                if experiment.studio_id == studio_id and experiment.game_id == game_id
            ]
        }

    @router.get("/{experiment_id}")
    async def read_experiment(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment = experiment_in_scope(studio_id, game_id, experiment_id)
        return _mapping(experiment.as_dict())

    @router.post("/{experiment_id}/start")
    async def start_experiment(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            return _mapping(service.start(experiment_id, actor=actor_of(who)).as_dict())
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error

    @router.post("/{experiment_id}/assign")
    async def assign_player(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        body: AssignBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            assignment = service.assign(
                experiment_id,
                body.player_id,
                context=body.context,
                secret_version=body.secret_version,
            )
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if assignment is None:
            return {"assigned": False, "reason": "not_eligible_or_layer_conflict"}
        return {"assigned": True, "assignment": assignment.as_dict()}

    @router.post("/{experiment_id}/expose")
    async def expose_player(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        body: ExposureBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            exposure = service.record_exposure(
                experiment_id,
                body.player_id,
                observed_variant=body.observed_variant,
                observed_fields=body.observed_fields,
            )
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(exposure.as_dict())

    @router.post("/{experiment_id}/outcomes", status_code=201)
    async def record_outcome(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        body: OutcomeBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            outcome = service.record_outcome(experiment_id, body.player_id, body.metric, body.value)
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(outcome.as_dict())

    @router.post("/{experiment_id}/guardrails/evaluate")
    async def evaluate_guardrails(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        body: GuardrailEvaluateBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            breaches = service.evaluate_guardrails(experiment_id, body.metrics)
            experiment = service.experiment(experiment_id)
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {
            "breaches": [breach.as_dict() for breach in breaches],
            "status": experiment.status,
        }

    @router.post("/{experiment_id}/stop")
    async def stop_experiment(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        body: StopBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            return _mapping(
                service.stop(experiment_id, actor=actor_of(who), reason=body.reason).as_dict()
            )
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error

    @router.post("/{experiment_id}/close")
    async def close_experiment(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            return _mapping(service.close(experiment_id, actor=actor_of(who)).as_dict())
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error

    @router.post("/{experiment_id}/decide")
    async def decide_experiment(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        body: DecisionBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            decided = service.decide(experiment_id, body.decision, actor=actor_of(who))
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return _mapping(decided.as_dict())

    @router.get("/{experiment_id}/analysis")
    async def experiment_analysis(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            return _mapping(service.analysis(experiment_id))
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error

    @router.post("/{experiment_id}/rebucket")
    async def rebucket_experiment(
        studio_id: str,
        game_id: str,
        experiment_id: str,
        body: RebucketBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        scope(who, studio_id, game_id)
        experiment_in_scope(studio_id, game_id, experiment_id)
        try:
            changed = service.rebucket(experiment_id, body.secret_version)
        except ExperimentError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return {"experiment_id": experiment_id, "changed": changed}

    return router
