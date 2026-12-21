"""Simulation run registry, assertion evaluation, and cancellation service."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from packages.domain.balance_assertions import (
    AssertionReport,
    BalanceTarget,
    BaselineResult,
    evaluate_assertions,
)
from packages.domain.simulation_spec import SimulationSpec
from packages.persistence.r2.artifacts import ArtifactStore
from packages.simulation.metrics import ModelBehavior
from packages.simulation.runner import (
    SimulationCheckpointStore,
    SimulationResult,
    SimulationRunner,
)


class SimulationServiceError(ValueError):
    """A simulation service operation violated its run or assertion contract."""


class SimulationService:
    """In-process simulation registry used by the API, workers, and Studio views."""

    def __init__(
        self,
        runner: SimulationRunner | None = None,
        *,
        artifact_store: ArtifactStore | None = None,
        checkpoint_store: SimulationCheckpointStore | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._runner = runner or SimulationRunner()
        self._artifact_store = artifact_store
        self._checkpoint_store = checkpoint_store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._results: dict[tuple[str, str, str], SimulationResult] = {}
        self._by_digest: dict[tuple[str, str, str], SimulationResult] = {}
        self._cancelled: dict[str, str] = {}

    def submit(
        self,
        spec: SimulationSpec,
        *,
        studio_id: str,
        game_id: str,
        behavior: ModelBehavior | None = None,
        assertions: Sequence[Mapping[str, Any]] = (),
    ) -> SimulationResult:
        with self._lock:
            if spec.digest in self._cancelled:
                raise SimulationServiceError("simulation_cancelled")
            key = (studio_id, game_id, spec.digest)
            existing = self._results.get(key)
            if existing is not None and not spec.force_recompute:
                return existing
            result = self._runner.run(
                spec,
                studio_id=studio_id,
                game_id=game_id,
                checkpoint_store=self._checkpoint_store,
                artifact_store=self._artifact_store,
                behavior=behavior,
                assertions=assertions,
            )
            self._results[key] = result
            self._by_digest[(studio_id, game_id, result.result_digest)] = result
            return result

    def _key_for(
        self, spec_digest: str, studio_id: str | None, game_id: str | None
    ) -> tuple[str, str, str]:
        if studio_id is not None or game_id is not None:
            if not studio_id or not game_id:
                raise SimulationServiceError("simulation_scope_required")
            return (studio_id, game_id, spec_digest)
        matches = sorted(key for key in self._results if key[2] == spec_digest)
        if not matches:
            raise SimulationServiceError("simulation_run_not_found")
        if len(matches) > 1:
            raise SimulationServiceError("simulation_scope_required")
        return matches[0]

    def result(
        self, spec_digest: str, *, studio_id: str | None = None, game_id: str | None = None
    ) -> SimulationResult:
        with self._lock:
            key = self._key_for(spec_digest, studio_id, game_id)
            found = self._results.get(key)
        if found is None:
            raise SimulationServiceError("simulation_run_not_found")
        return found

    def result_by_digest(
        self, result_digest: str, *, studio_id: str | None = None, game_id: str | None = None
    ) -> SimulationResult | None:
        with self._lock:
            if studio_id is not None or game_id is not None:
                if not studio_id or not game_id:
                    return None
                return self._by_digest.get((studio_id, game_id, result_digest))
            return next(
                (
                    result
                    for (_, _, digest), result in self._by_digest.items()
                    if digest == result_digest
                ),
                None,
            )

    def status(
        self, spec_digest: str, *, studio_id: str | None = None, game_id: str | None = None
    ) -> dict[str, Any]:
        with self._lock:
            if spec_digest in self._cancelled:
                return {
                    "spec_digest": spec_digest,
                    "status": "cancelled",
                    "reason": self._cancelled[spec_digest],
                }
            key = self._key_for(spec_digest, studio_id, game_id)
            found = self._results.get(key)
        if found is None:
            raise SimulationServiceError("simulation_run_not_found")
        return {
            "spec_digest": found.spec_digest,
            "result_digest": found.result_digest,
            "status": found.status,
            "completed_samples": found.completed_samples,
            "total_samples": found.total_samples,
            "artifacts": {key: dict(value) for key, value in sorted(found.artifacts.items())},
            "runtime": dict(found.runtime),
            "cached": found.cached,
        }

    def runs(
        self, *, studio_id: str | None = None, game_id: str | None = None
    ) -> tuple[SimulationResult, ...]:
        with self._lock:
            return tuple(
                result
                for (run_studio, run_game, _), result in self._results.items()
                if (studio_id is None or run_studio == studio_id)
                and (game_id is None or run_game == game_id)
            )

    def scope(
        self, spec_digest: str, *, studio_id: str | None = None, game_id: str | None = None
    ) -> tuple[str, str]:
        with self._lock:
            key = self._key_for(spec_digest, studio_id, game_id)
            found = self._results.get(key)
        if found is None:
            raise SimulationServiceError("simulation_run_not_found")
        return key[0], key[1]

    def cancel(self, spec_digest: str, reason: str) -> dict[str, Any]:
        if not reason:
            raise SimulationServiceError("simulation_cancel_reason_required")
        with self._lock:
            self._cancelled[spec_digest] = reason
        return {"spec_digest": spec_digest, "status": "cancelled", "reason": reason}

    def evaluate_assertions(
        self,
        spec_digest: str,
        targets: Sequence[BalanceTarget],
        *,
        baseline_result_digest: str | None = None,
        approval_comments: Mapping[str, str] | None = None,
        studio_id: str | None = None,
        game_id: str | None = None,
    ) -> AssertionReport:
        result = self.result(spec_digest, studio_id=studio_id, game_id=game_id)
        run_studio, run_game = self.scope(spec_digest, studio_id=studio_id, game_id=game_id)
        baseline: BaselineResult | None = None
        if baseline_result_digest is not None:
            baseline_result = self.result_by_digest(
                baseline_result_digest, studio_id=run_studio, game_id=run_game
            )
            if baseline_result is None:
                raise SimulationServiceError("baseline_result_not_found")
            baseline = BaselineResult(baseline_result.result_digest, baseline_result.aggregate)
        return evaluate_assertions(
            targets,
            result.aggregate,
            baseline=baseline,
            approval_comments=approval_comments,
        )
