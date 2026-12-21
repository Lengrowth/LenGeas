"""Publishing pipeline orchestration with resumable stages and canary gates."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from packages.domain.ids import new_uuid7
from packages.domain.registry import (
    ActorRef,
    InMemoryDefinitionRegistry,
    InMemoryModuleRegistry,
    ModuleLock,
    RegistryError,
)
from packages.domain.release_gate import (
    ReleaseEvidence,
    ReleaseGateError,
    ReleaseGateService,
    ReleaseReport,
)

STAGE_ORDER = (
    "freeze",
    "validate",
    "test",
    "migrate",
    "simulate",
    "report",
    "stage",
    "soak",
    "approve",
    "publish",
    "canary",
)
STAGE_STATUSES = frozenset({"pending", "running", "succeeded", "failed"})
OPERATION_STATUSES = frozenset({"pending", "running", "succeeded", "failed"})
CANARY_STEPS = (1, 10, 50, 100)
DEFAULT_SOAK = timedelta(hours=24)
DEFAULT_APPROVAL_WINDOW = timedelta(hours=48)
HEALTH_METRICS = frozenset({"error_rate", "latency", "integrity", "economy"})


class PublishingError(ValueError):
    """A publishing operation violated its pipeline, approval, or health contract."""


@dataclass(frozen=True, slots=True)
class StageFailure(RuntimeError):
    """A stage failed; the message names the failing check."""

    stage: str
    code: str

    def __str__(self) -> str:  # pragma: no cover - message shape is asserted in tests
        return f"{self.stage}:{self.code}"


@dataclass(frozen=True, slots=True)
class StageAttempt:
    """One recorded stage execution with content-addressed input and artifacts."""

    stage: str
    status: str
    input_digest: str
    artifact_digests: tuple[tuple[str, str], ...] = ()
    attempts: int = 0
    error_code: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.stage not in STAGE_ORDER:
            raise PublishingError("invalid_pipeline_stage")
        if self.status not in STAGE_STATUSES:
            raise PublishingError("invalid_stage_status")


@dataclass(frozen=True, slots=True)
class ApprovalRecord:
    """The repository owner's explicit approval of a production publication."""

    approver: ActorRef
    reason: str
    approved_at: datetime
    expires_at: datetime

    @property
    def human(self) -> bool:
        return self.approver.actor_kind == "account"


@dataclass(frozen=True, slots=True)
class CanaryState:
    """Assignment expansion state with the last passing step percentage."""

    current_step: int = 0
    assignment_percent: int = 0
    healthy: bool = False
    breached_metric: str = ""


@dataclass(frozen=True, slots=True)
class PublishingOperation:
    """One durable promotion operation; published artifacts are never cleaned."""

    operation_id: str
    game_id: str
    channel: str
    version: int
    created_by: ActorRef
    reason: str
    created_at: datetime
    status: str = "pending"
    stages: tuple[StageAttempt, ...] = field(default_factory=tuple)
    approval: ApprovalRecord | None = None
    canary: CanaryState = field(default_factory=CanaryState)
    emergency: bool = False
    completed_at: datetime | None = None
    failure_code: str = ""

    def __post_init__(self) -> None:
        if self.status not in OPERATION_STATUSES:
            raise PublishingError("invalid_operation_status")
        if not self.operation_id or not self.game_id or not self.version:
            raise PublishingError("operation_scope_required")


@dataclass(frozen=True, slots=True)
class PublishingEvent:
    """An immutable audit fact for every stage, approval, and channel move."""

    event_id: str
    event_type: str
    operation_id: str
    detail: Mapping[str, Any]
    occurred_at: datetime


StageHook = Callable[[str, Mapping[str, Any]], Mapping[str, Any]]
HealthMonitor = Callable[[str, int], Mapping[str, int]]
Signer = Callable[[bytes], str]


class InMemoryPublishingService:
    """Resumable pipeline engine; production persistence uses the Mongo operation store."""

    def __init__(
        self,
        registry: InMemoryDefinitionRegistry,
        modules: InMemoryModuleRegistry,
        *,
        stage_hooks: Mapping[str, StageHook] | None = None,
        health_monitor: HealthMonitor | None = None,
        signer: Signer | None = None,
        release_gate: ReleaseGateService | None = None,
        release_evidence_provider: Callable[[PublishingOperation], ReleaseEvidence] | None = None,
        soak: timedelta = DEFAULT_SOAK,
        approval_window: timedelta = DEFAULT_APPROVAL_WINDOW,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._registry = registry
        self._modules = modules
        self._hooks: dict[str, StageHook] = dict(stage_hooks or {})
        self._health_monitor = health_monitor
        self._signer = signer
        self._release_gate = release_gate
        self._release_evidence_provider = release_evidence_provider
        self._soak = soak
        self._approval_window = approval_window
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._operations: dict[str, PublishingOperation] = {}
        self._events: list[PublishingEvent] = []
        self._release_reports: dict[str, str] = {}

    def now(self) -> datetime:
        return self._clock()

    def _emit(self, operation_id: str, event_type: str, detail: Mapping[str, Any]) -> None:
        self._events.append(
            PublishingEvent(new_uuid7(), event_type, operation_id, dict(detail), self.now())
        )

    def create_operation(
        self,
        game_id: str,
        channel: str,
        version: int,
        actor: ActorRef,
        *,
        reason: str,
        emergency: bool = False,
    ) -> PublishingOperation:
        if not reason:
            raise PublishingError("operation_reason_required")
        with self._lock:
            operation = PublishingOperation(
                new_uuid7(),
                game_id,
                channel,
                version,
                actor,
                reason,
                self.now(),
                "pending",
                tuple(StageAttempt(stage, "pending", "") for stage in STAGE_ORDER),
                emergency=emergency,
            )
            self._operations[operation.operation_id] = operation
            self._emit(
                operation.operation_id,
                "publishing.operation_created.v1",
                {"version": version, "channel": channel, "emergency": emergency},
            )
            return operation

    def operation(self, operation_id: str) -> PublishingOperation:
        with self._lock:
            found = self._operations.get(operation_id)
            if found is None:
                raise PublishingError("operation_not_found")
            return found

    def operations(self) -> tuple[PublishingOperation, ...]:
        with self._lock:
            return tuple(self._operations.values())

    def release_report(self, operation_id: str) -> str:
        with self._lock:
            report = self._release_reports.get(operation_id)
            if report is None:
                raise PublishingError("release_report_not_found")
            return report

    def _stage_input(self, operation: PublishingOperation, stage: str) -> str:
        try:
            version = self._registry.read_version(operation.game_id, operation.version)
            base = f"{operation.game_id}:{operation.version}:{version.bundle_digest}"
        except RegistryError:
            base = f"{operation.game_id}:{operation.version}:missing"
        prior = [item for item in operation.stages if item.status == "succeeded"]
        chain = "".join(item.input_digest for item in prior)
        return hashlib.sha256(f"{stage}:{base}:{chain}".encode()).hexdigest()

    def advance(self, operation_id: str, actor: ActorRef) -> PublishingOperation:
        """Run the next pending stage; successful stages are never re-run on resume."""
        with self._lock:
            operation = self._operation_locked(operation_id)
            if operation.status in {"succeeded"}:
                return operation
            if operation.status == "failed":
                raise PublishingError("operation_failed")
            updated = replace(operation, status="running")
            for index, stage in enumerate(STAGE_ORDER):
                current = updated.stages[index]
                if current.status == "succeeded":
                    continue
                updated = self._run_stage(updated, stage, actor)
                if updated.status == "failed":
                    return updated
            completed = replace(updated, status="succeeded", completed_at=self.now())
            self._operations[operation_id] = completed
            self._emit(operation_id, "publishing.operation_succeeded.v1", {})
            return completed

    def resume(self, operation_id: str, actor: ActorRef) -> PublishingOperation:
        """Retry a failed operation; succeeded content-addressed stages are skipped."""
        with self._lock:
            operation = self._operation_locked(operation_id)
            if operation.status != "failed":
                raise PublishingError("operation_not_failed")
            stages = []
            for attempt in operation.stages:
                if attempt.status == "failed":
                    stages.append(replace(attempt, status="pending", error_code=""))
                else:
                    stages.append(attempt)
            resumed = replace(operation, status="pending", stages=tuple(stages), failure_code="")
            self._operations[operation_id] = resumed
            self._emit(operation_id, "publishing.operation_resumed.v1", {})
            return self.advance(operation_id, actor)

    def _operation_locked(self, operation_id: str) -> PublishingOperation:
        found = self._operations.get(operation_id)
        if found is None:
            raise PublishingError("operation_not_found")
        return found

    def _run_stage(
        self, operation: PublishingOperation, stage: str, actor: ActorRef
    ) -> PublishingOperation:
        input_digest = self._stage_input(operation, stage)
        index = STAGE_ORDER.index(stage)
        started = self.now()
        running = replace(
            operation,
            stages=tuple(
                replace(
                    item,
                    status="running",
                    started_at=started,
                    input_digest=item.input_digest or input_digest,
                )
                if position == index
                else item
                for position, item in enumerate(operation.stages)
            ),
            status="running",
        )
        self._operations[operation.operation_id] = running
        try:
            artifacts = self._execute_stage(running, stage, actor)
            finished = self.now()
            current_state = self._operations[running.operation_id]
            completed = replace(
                current_state,
                status="running",
                stages=tuple(
                    replace(
                        item,
                        status="succeeded",
                        finished_at=finished,
                        attempts=item.attempts + 1,
                        input_digest=input_digest,
                        artifact_digests=tuple(sorted(artifacts.items())),
                    )
                    if position == index
                    else item
                    for position, item in enumerate(current_state.stages)
                ),
            )
            self._operations[operation.operation_id] = completed
            self._emit(
                operation.operation_id,
                "publishing.stage_succeeded.v1",
                {"stage": stage, "input_digest": input_digest},
            )
            return completed
        except StageFailure as failure:
            finished = self.now()
            failed_stage = replace(
                running.stages[index],
                status="failed",
                finished_at=finished,
                attempts=running.stages[index].attempts + 1,
                input_digest=input_digest,
                error_code=failure.code,
            )
            failed = replace(
                running,
                status="failed",
                failure_code=failure.code,
                stages=tuple(
                    failed_stage if position == index else item
                    for position, item in enumerate(running.stages)
                ),
            )
            self._operations[operation.operation_id] = failed
            self._emit(
                operation.operation_id,
                "publishing.stage_failed.v1",
                {"stage": stage, "error_code": failure.code},
            )
            return failed

    def _execute_stage(
        self, operation: PublishingOperation, stage: str, actor: ActorRef
    ) -> Mapping[str, str]:
        if stage == "freeze":
            return self._stage_freeze(operation)
        if stage == "validate":
            return self._stage_validate(operation)
        if stage == "report":
            return self._stage_report(operation)
        if stage == "stage":
            return self._stage_promote(operation, actor, "staging")
        if stage == "soak":
            return self._stage_soak(operation)
        if stage == "approve":
            return self._stage_approve(operation)
        if stage == "publish":
            return self._stage_publish(operation, actor)
        if stage == "canary":
            return self._stage_canary(operation, actor)
        hook = self._hooks.get(stage)
        if hook is None:
            raise StageFailure(stage, "stage_hook_missing")
        result = hook(stage, {"operation": operation.operation_id, "game_id": operation.game_id})
        return {str(key): str(value) for key, value in dict(result).items()}

    def _stage_freeze(self, operation: PublishingOperation) -> Mapping[str, str]:
        try:
            version = self._registry.read_version(operation.game_id, operation.version)
        except RegistryError as error:
            raise StageFailure("freeze", str(error)) from error
        return {"bundle_digest": version.bundle_digest}

    def _stage_validate(self, operation: PublishingOperation) -> Mapping[str, str]:
        version = self._registry.read_version(operation.game_id, operation.version)
        try:
            releases = self._modules.resolve(_module_requirements(version.module_locks))
        except RegistryError as error:
            raise StageFailure("validate", str(error)) from error
        engine_digests = {release.digest for release in releases}
        return {
            "modules_resolved": str(len(releases)),
            "module_digest_root": hashlib.sha256(
                "".join(sorted(engine_digests)).encode()
            ).hexdigest(),
        }

    def _stage_report(self, operation: PublishingOperation) -> Mapping[str, str]:
        version = self._registry.read_version(operation.game_id, operation.version)
        payload = {
            "game_id": operation.game_id,
            "version": operation.version,
            "bundle_digest": version.bundle_digest,
            "schema_digest": version.schema_digest,
            "module_locks": [
                {"module_id": lock.module_id, "version": lock.version, "digest": lock.digest}
                for lock in version.module_locks
            ],
        }
        import json

        gate_report: ReleaseReport | None = None
        if self._release_gate is not None or self._release_evidence_provider is not None:
            if self._release_gate is None or self._release_evidence_provider is None:
                raise StageFailure("report", "release_gate_unconfigured")
            try:
                evidence = self._release_evidence_provider(operation)
                gate_report = self._release_gate.evaluate(evidence)
            except ReleaseGateError as error:
                raise StageFailure("report", f"release_gate_invalid:{error}") from error
            payload["release_gate"] = gate_report.as_dict()
        report = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        signature = ""
        if self._signer is not None:
            signature = self._signer(report.encode())
        self._release_reports[operation.operation_id] = report
        artifacts: dict[str, str] = {
            "release_report_sha256": hashlib.sha256(report.encode()).hexdigest(),
        }
        if signature:
            artifacts["release_report_signature"] = signature[:64]
        if gate_report is not None and not gate_report.passed:
            code = gate_report.blockers[0].code if gate_report.blockers else "unknown"
            raise StageFailure("report", f"release_gate_blocked:{code}")
        return artifacts

    def _stage_promote(
        self, operation: PublishingOperation, actor: ActorRef, target: str
    ) -> Mapping[str, str]:
        try:
            current = self._registry.read_version(operation.game_id, operation.version)
            if current.status == "draft":
                self._registry.transition_version(
                    operation.game_id,
                    operation.version,
                    "testing",
                    actor,
                    reason=operation.reason,
                    now=self.now(),
                )
            self._registry.transition_version(
                operation.game_id,
                operation.version,
                target,
                actor,
                reason=operation.reason,
                now=self.now(),
            )
        except RegistryError as error:
            raise StageFailure("stage", str(error)) from error
        return {"transitioned_to": target}

    def _stage_soak(self, operation: PublishingOperation) -> Mapping[str, str]:
        stage_attempt = next(item for item in operation.stages if item.stage == "stage")
        if stage_attempt.status != "succeeded" or stage_attempt.finished_at is None:
            raise StageFailure("soak", "staging_time_unknown")
        if not operation.emergency:
            elapsed = self.now() - stage_attempt.finished_at
            if elapsed < self._soak:
                raise StageFailure("soak", "soak_window_incomplete")
        return {"soaked": "true"}

    def _stage_approve(self, operation: PublishingOperation) -> Mapping[str, str]:
        approval = operation.approval
        if approval is None:
            raise StageFailure("approve", "approval_missing")
        if not approval.human:
            raise StageFailure("approve", "approval_not_human")
        if self.now() > approval.expires_at:
            raise StageFailure("approve", "approval_expired")
        return {"approved_by": approval.approver.actor_id}

    def _stage_publish(self, operation: PublishingOperation, actor: ActorRef) -> Mapping[str, str]:
        try:
            self._registry.transition_version(
                operation.game_id,
                operation.version,
                "published",
                actor,
                reason=operation.reason,
                now=self.now(),
            )
            self._registry.point_channel(
                operation.game_id,
                operation.channel,
                operation.version,
                actor,
                reason=operation.reason,
                now=self.now(),
            )
        except RegistryError as error:
            raise StageFailure("publish", str(error)) from error
        return {"channel": operation.channel, "version": str(operation.version)}

    def _stage_canary(self, operation: PublishingOperation, actor: ActorRef) -> Mapping[str, str]:
        if self._health_monitor is None:
            raise StageFailure("canary", "health_monitor_missing")
        previous = self._previous_version(operation)
        for step in CANARY_STEPS:
            metrics = self._health_monitor(operation.game_id, step)
            breached = [name for name in sorted(HEALTH_METRICS) if int(metrics.get(name, 0)) != 0]
            if breached:
                if previous is None:
                    raise StageFailure("canary", f"health_breach:{breached[0]}")
                self._registry.point_channel(
                    operation.game_id,
                    operation.channel,
                    previous,
                    actor,
                    reason=f"automatic rollback: {breached[0]} breach at {step} percent",
                    now=self.now(),
                )
                self._emit(
                    operation.operation_id,
                    "publishing.canary_rolled_back.v1",
                    {"step": step, "metric": breached[0]},
                )
                raise StageFailure("canary", f"health_breach:{breached[0]}")
            self._emit(
                operation.operation_id,
                "publishing.canary_expanded.v1",
                {"step": step},
            )
        healthy = replace(
            operation.canary, current_step=len(CANARY_STEPS), assignment_percent=100, healthy=True
        )
        self._operations[operation.operation_id] = replace(operation, canary=healthy)
        return {"assignment_percent": "100"}

    def _previous_version(self, operation: PublishingOperation) -> int | None:
        version = self._registry.read_version(operation.game_id, operation.version)
        return version.parent_version

    def record_approval(
        self,
        operation_id: str,
        approver: ActorRef,
        *,
        reason: str,
    ) -> PublishingOperation:
        if approver.actor_kind != "account":
            raise PublishingError("approval_not_human")
        if not reason:
            raise PublishingError("approval_reason_required")
        with self._lock:
            operation = self._operation_locked(operation_id)
            approved_at = self.now()
            approval = ApprovalRecord(
                approver, reason, approved_at, approved_at + self._approval_window
            )
            updated = replace(operation, approval=approval)
            self._operations[operation_id] = updated
            self._emit(
                operation_id,
                "publishing.approval_recorded.v1",
                {"approver": approver.actor_id, "actor_kind": approver.actor_kind},
            )
            return updated

    def events(self) -> tuple[PublishingEvent, ...]:
        with self._lock:
            return tuple(self._events)


def _module_requirements(locks: tuple[ModuleLock, ...]) -> tuple[Any, ...]:
    from packages.domain.registry import ModuleRequirement

    return tuple(ModuleRequirement(lock.module_id, lock.version, lock.digest) for lock in locks)


def reconstruct_from_events(
    events: tuple[PublishingEvent, ...],
) -> dict[str, Any]:
    """Rebuild operation stage/approval/canary history from the audit stream."""
    operations: dict[str, dict[str, Any]] = {}
    for event in events:
        record = operations.setdefault(
            event.operation_id,
            {"stages": [], "approval": None, "canary": [], "status": "pending"},
        )
        if event.event_type == "publishing.operation_created.v1":
            record.update(
                {
                    "game_id": event.detail.get("game_id"),
                    "version": event.detail.get("version"),
                    "channel": event.detail.get("channel"),
                    "status": "pending",
                }
            )
        elif event.event_type == "publishing.stage_succeeded.v1":
            record["stages"].append(event.detail.get("stage"))
            record["status"] = "running"
        elif event.event_type == "publishing.stage_failed.v1":
            record["stages"].append(event.detail.get("stage"))
            record["status"] = "failed"
        elif event.event_type == "publishing.approval_recorded.v1":
            record["approval"] = event.detail.get("approver")
        elif event.event_type == "publishing.canary_expanded.v1":
            record["canary"].append(event.detail.get("step"))
        elif event.event_type == "publishing.canary_rolled_back.v1":
            record["status"] = "failed"
        elif event.event_type == "publishing.operation_succeeded.v1":
            record["status"] = "succeeded"
    return operations
