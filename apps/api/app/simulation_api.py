"""Authenticated Phase 11 simulation, assertion, and release-gate routes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from decimal import Decimal
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.domain.balance_assertions import BalanceAssertionError, parse_balance_targets
from packages.domain.release_gate import (
    DataQualityEvidence,
    ExperimentCompatibilityReport,
    MonetizationSafetyReport,
    ReleaseEvidence,
    ReleaseGateError,
    ReleaseGateService,
    SimulationEvidence,
)
from packages.domain.simulation_spec import (
    ARTIFACT_KINDS,
    REQUIRED_METRICS,
    AdBehavior,
    NetworkBehavior,
    PaymentBehavior,
    SessionSchedule,
    SimulationBudget,
    SimulationError,
    SimulationSpec,
    SyntheticProfile,
    default_profile_catalog,
)
from packages.domain.studio_views import (
    assertion_report_view,
    release_gate_view,
    simulation_run_view,
)
from packages.simulation.service import SimulationServiceError

TrustedIdentity = Callable[[], Awaitable[tuple[Any, Any]]]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProfileBody(StrictModel):
    kind: str
    sessions_per_day: int = Field(ge=1)
    session_length_minutes: int = Field(ge=1)
    action_gap_seconds: int = Field(ge=0)
    spend_probability: float = Field(ge=0, le=1)
    rewarded_ad_probability: float = Field(ge=0, le=1)
    offline_probability: float = Field(ge=0, le=1)
    goal: str = Field(min_length=1)
    description: str = ""


class ScheduleBody(StrictModel):
    active_hours: list[int] = Field(default_factory=lambda: [9, 12, 15, 18, 20, 21, 22])
    days: int = Field(default=7, ge=1)


class NetworkBody(StrictModel):
    packet_loss_ratio: float = Field(default=0.0, ge=0, le=1)
    latency_ms_p95: int = Field(default=80, ge=0)
    disconnect_probability_per_session: float = Field(default=0.01, ge=0, le=1)


class PaymentBody(StrictModel):
    purchase_probability_multiplier: float = Field(default=1.0, ge=0)
    refund_probability: float = Field(default=0.0, ge=0, le=1)
    chargeback_probability: float = Field(default=0.0, ge=0, le=1)


class AdBehaviorBody(StrictModel):
    impression_probability: float = Field(default=0.5, ge=0, le=1)
    click_probability: float = Field(default=0.05, ge=0, le=1)


class BudgetBody(StrictModel):
    cpu_seconds: int = Field(default=3600, ge=1)
    memory_mb: int = Field(default=4096, ge=1)
    wall_clock_seconds: int = Field(default=7200, ge=1)
    cost_usd_cap: float = Field(default=5.0, gt=0)


class SimulationRunBody(StrictModel):
    engine_digest: str = Field(min_length=64, max_length=64)
    schema_digest: str = Field(min_length=64, max_length=64)
    definition_digest: str = Field(min_length=64, max_length=64)
    module_digests: dict[str, str] = Field(min_length=1)
    save_schema_version: int = Field(default=1, ge=1)
    strategy_version: str = Field(min_length=1, max_length=64)
    profiles: list[ProfileBody] | None = None
    cohort_size: int = Field(default=4, ge=1)
    seeds: list[int] = Field(min_length=1)
    simulated_hours: int = Field(default=24, ge=1)
    schedule: ScheduleBody = Field(default_factory=ScheduleBody)
    network: NetworkBody = Field(default_factory=NetworkBody)
    payment: PaymentBody = Field(default_factory=PaymentBody)
    ad: AdBehaviorBody = Field(default_factory=AdBehaviorBody)
    metrics: list[str] = Field(default_factory=lambda: list(REQUIRED_METRICS))
    budget: BudgetBody = Field(default_factory=BudgetBody)
    force_recompute: bool = False
    artifacts: list[str] = Field(default_factory=lambda: list(ARTIFACT_KINDS))


class AssertionTargetBody(StrictModel):
    assertion_id: str = Field(min_length=1, max_length=128)
    metric: str
    cohort: str = "overall"
    percentile: str = "mean"
    dimension: str | None = None
    min_value: str | int | Decimal | None = None
    max_value: str | int | Decimal | None = None
    min_sample_size: int = Field(default=1, ge=1)
    severity: str = "blocking"
    baseline_result_digest: str | None = None
    effect_size_limit: str | int | Decimal | None = None
    description: str = ""


class AssertionsBody(StrictModel):
    targets: list[AssertionTargetBody] = Field(min_length=1)
    baseline_result_digest: str | None = None
    approval_comments: dict[str, str] = Field(default_factory=dict)


class CancelBody(StrictModel):
    reason: str = Field(min_length=1, max_length=512)


class SimulationEvidenceBody(StrictModel):
    spec_digest: str = Field(min_length=64, max_length=64)
    result_digest: str = Field(min_length=64, max_length=64)
    repeated_digests_match: bool
    artifact_digests: dict[str, str]
    profiles: list[str]
    metrics: list[str]
    cost_usd: str | int | Decimal
    cost_budget_usd: str | int | Decimal


class ExperimentCompatibilityBody(StrictModel):
    experiment_ids: list[str] = Field(default_factory=list)
    incompatible: list[str] = Field(default_factory=list)
    invalid_results: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    checked: int = Field(default=0, ge=0)


class MonetizationSafetyBody(StrictModel):
    ads_policy_passed: bool
    offers_policy_passed: bool
    kill_switches_ready: bool
    purchase_reconciliation_ok: bool
    blockers: list[str] = Field(default_factory=list)


class DataQualityBody(StrictModel):
    valid: bool
    invalid_markers: list[str] = Field(default_factory=list)
    reason: str = ""


class ReleaseGateBody(StrictModel):
    simulation: SimulationEvidenceBody
    targets: list[AssertionTargetBody] = Field(min_length=1)
    baseline_result_digest: str | None = None
    approval_comments: dict[str, str] = Field(default_factory=dict)
    experiment_compatibility: ExperimentCompatibilityBody
    monetization_safety: MonetizationSafetyBody
    data_quality: DataQualityBody
    definition_digest: str | None = None


def _status(code: str) -> int:
    if code in {"simulation_run_not_found", "baseline_result_not_found"}:
        return 404
    if code == "simulation_cancelled":
        return 409
    return 422


def _mapping(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], dict(value))


def _build_spec(body: SimulationRunBody) -> SimulationSpec:
    profiles = (
        tuple(
            SyntheticProfile(
                profile.kind,
                profile.sessions_per_day,
                profile.session_length_minutes,
                profile.action_gap_seconds,
                profile.spend_probability,
                profile.rewarded_ad_probability,
                profile.offline_probability,
                profile.goal,
                profile.description,
            )
            for profile in body.profiles
        )
        if body.profiles is not None
        else default_profile_catalog()
    )
    try:
        return SimulationSpec(
            engine_digest=body.engine_digest,
            schema_digest=body.schema_digest,
            definition_digest=body.definition_digest,
            module_digests=body.module_digests,
            save_schema_version=body.save_schema_version,
            strategy_version=body.strategy_version,
            profiles=profiles,
            cohort_size=body.cohort_size,
            seeds=tuple(body.seeds),
            simulated_hours=body.simulated_hours,
            schedule=SessionSchedule(tuple(body.schedule.active_hours), body.schedule.days),
            network=NetworkBehavior(
                body.network.packet_loss_ratio,
                body.network.latency_ms_p95,
                body.network.disconnect_probability_per_session,
            ),
            payment=PaymentBehavior(
                body.payment.purchase_probability_multiplier,
                body.payment.refund_probability,
                body.payment.chargeback_probability,
            ),
            ad=AdBehavior(body.ad.impression_probability, body.ad.click_probability),
            metrics=tuple(body.metrics),
            budget=SimulationBudget(
                body.budget.cpu_seconds,
                body.budget.memory_mb,
                body.budget.wall_clock_seconds,
                body.budget.cost_usd_cap,
            ),
            force_recompute=body.force_recompute,
            artifacts=tuple(body.artifacts),
        )
    except SimulationError as error:
        raise HTTPException(422, detail={"code": str(error)}) from error


def create_simulation_router(
    service: Any,
    gate: ReleaseGateService,
    trusted_identity: TrustedIdentity,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/studios/{studio_id}/games/{game_id}")

    async def identity() -> tuple[Any, Any]:
        try:
            result: tuple[Any, Any] = await trusted_identity()
        except Exception as error:
            raise HTTPException(401, detail={"code": "authentication_required"}) from error
        return result

    def studio_scope(who: tuple[Any, Any], studio_id: str) -> None:
        if str(getattr(who[0], "studio_id", "")) != studio_id:
            raise HTTPException(403, detail={"code": "studio_scope_mismatch"})

    def check_run_scope(studio_id: str, game_id: str, spec_digest: str) -> None:
        try:
            run_studio, run_game = service.scope(spec_digest, studio_id=studio_id, game_id=game_id)
        except SimulationServiceError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        if run_studio != studio_id or run_game != game_id:
            raise HTTPException(404, detail={"code": "simulation_run_not_found"})

    @router.post("/simulations/runs", status_code=201)
    async def submit_run(
        studio_id: str,
        game_id: str,
        body: SimulationRunBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        spec = _build_spec(body)
        try:
            result = service.submit(spec, studio_id=studio_id, game_id=game_id)
        except (SimulationServiceError, SimulationError) as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return simulation_run_view(result)

    @router.get("/simulations/runs")
    async def list_runs(
        studio_id: str,
        game_id: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        return {
            "runs": [
                simulation_run_view(result)
                for result in service.runs(studio_id=studio_id, game_id=game_id)
            ]
        }

    @router.get("/simulations/runs/{spec_digest}")
    async def read_run(
        studio_id: str,
        game_id: str,
        spec_digest: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        check_run_scope(studio_id, game_id, spec_digest)
        try:
            return _mapping(service.status(spec_digest, studio_id=studio_id, game_id=game_id))
        except SimulationServiceError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error

    @router.get("/simulations/runs/{spec_digest}/result")
    async def read_run_result(
        studio_id: str,
        game_id: str,
        spec_digest: str,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        check_run_scope(studio_id, game_id, spec_digest)
        try:
            return _mapping(
                service.result(spec_digest, studio_id=studio_id, game_id=game_id).as_dict()
            )
        except SimulationServiceError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error

    @router.post("/simulations/runs/{spec_digest}/assertions")
    async def evaluate_run_assertions(
        studio_id: str,
        game_id: str,
        spec_digest: str,
        body: AssertionsBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        check_run_scope(studio_id, game_id, spec_digest)
        try:
            targets = parse_balance_targets([target.model_dump() for target in body.targets])
            report = service.evaluate_assertions(
                spec_digest,
                targets,
                baseline_result_digest=body.baseline_result_digest,
                approval_comments=body.approval_comments,
                studio_id=studio_id,
                game_id=game_id,
            )
        except (BalanceAssertionError, SimulationServiceError) as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return assertion_report_view(report)

    @router.post("/simulations/runs/{spec_digest}/cancel")
    async def cancel_run(
        studio_id: str,
        game_id: str,
        spec_digest: str,
        body: CancelBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        check_run_scope(studio_id, game_id, spec_digest)
        try:
            return _mapping(service.cancel(spec_digest, body.reason))
        except SimulationServiceError as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error

    @router.post("/release-gate/evaluate")
    async def evaluate_release_gate(
        studio_id: str,
        game_id: str,
        body: ReleaseGateBody,
        who: tuple[Any, Any] = Depends(identity),
    ) -> Mapping[str, Any]:
        studio_scope(who, studio_id)
        check_run_scope(studio_id, game_id, body.simulation.spec_digest)
        try:
            stored = service.result(
                body.simulation.spec_digest, studio_id=studio_id, game_id=game_id
            )
            if body.simulation.result_digest != stored.result_digest:
                raise HTTPException(422, detail={"code": "release_gate_result_mismatch"})
            stored_artifacts = {kind: entry["digest"] for kind, entry in stored.artifacts.items()}
            if dict(body.simulation.artifact_digests) != stored_artifacts:
                raise HTTPException(422, detail={"code": "release_gate_artifact_mismatch"})
            stored_profiles = tuple(
                str(value) for value in stored.aggregate.get("profile_kinds", ())
            )
            if tuple(body.simulation.profiles) != stored_profiles and set(
                body.simulation.profiles
            ) != set(stored_profiles):
                raise HTTPException(422, detail={"code": "release_gate_profiles_mismatch"})
            stored_metrics = tuple(str(value) for value in stored.aggregate.get("metrics", ()))
            if tuple(body.simulation.metrics) != stored_metrics and set(
                body.simulation.metrics
            ) != set(stored_metrics):
                raise HTTPException(422, detail={"code": "release_gate_metrics_mismatch"})
            targets = parse_balance_targets([target.model_dump() for target in body.targets])
            balance_report = service.evaluate_assertions(
                body.simulation.spec_digest,
                targets,
                baseline_result_digest=body.baseline_result_digest,
                approval_comments=body.approval_comments,
                studio_id=studio_id,
                game_id=game_id,
            )
            evidence = ReleaseEvidence(
                studio_id=studio_id,
                game_id=game_id,
                definition_digest=body.definition_digest,
                simulation=SimulationEvidence(
                    spec_digest=body.simulation.spec_digest,
                    result_digest=stored.result_digest,
                    repeated_digests_match=body.simulation.repeated_digests_match,
                    artifact_digests=stored_artifacts,
                    profiles=stored_profiles,
                    metrics=stored_metrics,
                    cost_usd=str(stored.runtime["estimated_cost_usd"]),
                    cost_budget_usd=str(stored.runtime["budget_cost_usd_cap"]),
                ),
                balance_report=balance_report,
                experiment_compatibility=ExperimentCompatibilityReport(
                    tuple(body.experiment_compatibility.experiment_ids),
                    tuple(body.experiment_compatibility.incompatible),
                    tuple(body.experiment_compatibility.invalid_results),
                    tuple(body.experiment_compatibility.blockers),
                    body.experiment_compatibility.checked,
                ),
                monetization_safety=MonetizationSafetyReport(
                    body.monetization_safety.ads_policy_passed,
                    body.monetization_safety.offers_policy_passed,
                    body.monetization_safety.kill_switches_ready,
                    body.monetization_safety.purchase_reconciliation_ok,
                    tuple(body.monetization_safety.blockers),
                ),
                data_quality=DataQualityEvidence(
                    body.data_quality.valid,
                    tuple(body.data_quality.invalid_markers),
                    body.data_quality.reason,
                ),
            )
            report = gate.evaluate(evidence)
        except (
            BalanceAssertionError,
            SimulationServiceError,
            ReleaseGateError,
        ) as error:
            raise HTTPException(_status(str(error)), detail={"code": str(error)}) from error
        return release_gate_view(report)

    return router
