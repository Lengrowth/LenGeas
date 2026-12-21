"""Headless simulation runner with checkpointed Spot-safe sample execution."""

from __future__ import annotations

import hashlib
import threading
import time
import tracemalloc
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Protocol

from packages.domain.simulation_spec import (
    ResultCache,
    SimulationError,
    SimulationSpec,
    StoredResult,
)
from packages.persistence.r2.artifacts import ArtifactStore, digest_bytes, object_key
from packages.runtime.src.lengeas_runtime.serialization import canonical_bytes
from packages.simulation.metrics import (
    ModelBehavior,
    SampleOutcome,
    SimulationRunnerError,
    aggregate_samples,
    decimal_text,
    sample_key,
    sampled_trace,
    simulate_sample,
)


@dataclass(frozen=True, slots=True)
class SimulationCheckpoint:
    """Durable progress for one specification: completed samples only."""

    spec_digest: str
    completed_keys: tuple[str, ...]
    outcomes: tuple[SampleOutcome, ...]

    def __post_init__(self) -> None:
        if len(self.spec_digest) != 64:
            raise SimulationRunnerError("checkpoint_spec_digest_invalid")
        if len(set(self.completed_keys)) != len(self.completed_keys):
            raise SimulationRunnerError("checkpoint_duplicate_sample")
        if tuple(sorted(self.completed_keys)) != tuple(sorted(item.key for item in self.outcomes)):
            raise SimulationRunnerError("checkpoint_outcome_mismatch")

    @property
    def completed(self) -> int:
        return len(self.completed_keys)


class SimulationCheckpointStore(Protocol):
    def load(self, spec_digest: str) -> SimulationCheckpoint | None: ...

    def save(self, checkpoint: SimulationCheckpoint) -> None: ...


class InMemorySimulationCheckpointStore:
    """Thread-safe checkpoint store mirroring the Mongo collection contract."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._checkpoints: dict[str, SimulationCheckpoint] = {}

    def load(self, spec_digest: str) -> SimulationCheckpoint | None:
        with self._lock:
            return self._checkpoints.get(spec_digest)

    def save(self, checkpoint: SimulationCheckpoint) -> None:
        with self._lock:
            existing = self._checkpoints.get(checkpoint.spec_digest)
            if existing is not None and existing.completed > checkpoint.completed:
                raise SimulationRunnerError("checkpoint_regression")
            self._checkpoints[checkpoint.spec_digest] = checkpoint


class SimulationInterrupted(RuntimeError):
    """Raised when a Spot/worker stop interrupts a resumable run."""

    def __init__(self, checkpoint: SimulationCheckpoint) -> None:
        super().__init__("simulation_interrupted")
        self.checkpoint = checkpoint


@dataclass(frozen=True, slots=True)
class SimulationResult:
    spec_digest: str
    result_digest: str
    behavior_digest: str
    status: str
    completed_samples: int
    total_samples: int
    aggregate: Mapping[str, Any]
    sampled_trace: tuple[Mapping[str, Any], ...]
    environment: Mapping[str, Any]
    runtime: Mapping[str, Any]
    artifacts: Mapping[str, Mapping[str, str]]
    cached: bool = False

    def manifest(self) -> dict[str, Any]:
        return {
            "spec_digest": self.spec_digest,
            "result_digest": self.result_digest,
            "behavior_digest": self.behavior_digest,
            "status": self.status,
            "completed_samples": self.completed_samples,
            "total_samples": self.total_samples,
            "artifacts": {key: dict(value) for key, value in sorted(self.artifacts.items())},
            "runtime": dict(self.runtime),
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.manifest(),
            "aggregate": dict(self.aggregate),
            "sampled_trace": [dict(item) for item in self.sampled_trace],
            "environment": dict(self.environment),
            "cached": self.cached,
        }


def _aggregate_parquet(aggregate: Mapping[str, Any]) -> bytes:
    """Deterministic Parquet table for aggregate metric summaries."""
    import pyarrow as pa  # type: ignore[import-untyped]
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    rows: list[dict[str, str]] = []

    def add_section(scope: str, cohort: str, section: Mapping[str, Any]) -> None:
        for metric in sorted(section):
            if metric == "sample_count":
                continue
            value = section[metric]
            if isinstance(value, Mapping):
                for dimension in sorted(value):
                    nested = value[dimension]
                    if isinstance(nested, Mapping):
                        for statistic in sorted(nested):
                            item = nested[statistic]
                            if isinstance(item, (str, int, Decimal)) and not isinstance(item, bool):
                                rows.append(
                                    {
                                        "scope": scope,
                                        "cohort": cohort,
                                        "metric": metric,
                                        "dimension": str(dimension),
                                        "statistic": str(statistic),
                                        "value": str(item),
                                    }
                                )
                    elif isinstance(nested, (str, int, Decimal)) and not isinstance(nested, bool):
                        rows.append(
                            {
                                "scope": scope,
                                "cohort": cohort,
                                "metric": metric,
                                "dimension": str(dimension),
                                "statistic": "value",
                                "value": str(nested),
                            }
                        )
            elif isinstance(value, (str, int, Decimal)) and not isinstance(value, bool):
                rows.append(
                    {
                        "scope": scope,
                        "cohort": cohort,
                        "metric": metric,
                        "dimension": "",
                        "statistic": "value",
                        "value": str(value),
                    }
                )

    overall = aggregate.get("overall", {})
    if isinstance(overall, Mapping):
        add_section("overall", "overall", overall)
    cohorts = aggregate.get("cohorts", {})
    if isinstance(cohorts, Mapping):
        for kind in sorted(cohorts):
            section = cohorts[kind]
            if isinstance(section, Mapping):
                add_section("cohort", str(kind), section)
    rows.sort(
        key=lambda row: (
            row["scope"],
            row["cohort"],
            row["metric"],
            row["dimension"],
            row["statistic"],
        )
    )
    table = pa.table(
        {
            "scope": pa.array([row["scope"] for row in rows], type=pa.string()),
            "cohort": pa.array([row["cohort"] for row in rows], type=pa.string()),
            "metric": pa.array([row["metric"] for row in rows], type=pa.string()),
            "dimension": pa.array([row["dimension"] for row in rows], type=pa.string()),
            "statistic": pa.array([row["statistic"] for row in rows], type=pa.string()),
            "value": pa.array([row["value"] for row in rows], type=pa.string()),
        }
    )
    sink = pa.BufferOutputStream()
    pq.write_table(
        table,
        sink,
        compression="zstd",
        use_dictionary=False,
        write_statistics=True,
        row_group_size=10_000,
        version="2.6",
    )
    return bytes(sink.getvalue())


def _artifact_payloads(
    spec: SimulationSpec,
    aggregate: Mapping[str, Any],
    trace: Sequence[Mapping[str, Any]],
    environment: Mapping[str, Any],
    outcomes: Sequence[SampleOutcome],
    assertions: Sequence[Mapping[str, Any]],
) -> dict[str, bytes]:
    payloads: dict[str, bytes] = {
        "inputs": spec.canonical_payload(),
        "logs": canonical_bytes(
            {
                "lines": [
                    f"sample {outcome.key} profile {outcome.profile_kind} digest {outcome.digest}"
                    for outcome in outcomes
                ]
            }
        ),
        "aggregate": _aggregate_parquet(aggregate),
        "sampled_trace": canonical_bytes({"trace": list(trace)}),
        "environment": canonical_bytes(dict(environment)),
        "assertions": canonical_bytes(
            {"assertions": [dict(assertion) for assertion in assertions]}
        ),
    }
    return {kind: payloads[kind] for kind in spec.artifacts}


class SimulationRunner:
    """Execute pinned specifications with checkpoints and content-addressed cache."""

    def __init__(self, result_cache: ResultCache | None = None) -> None:
        self._cache = result_cache or ResultCache()
        self._lock = threading.RLock()
        self._results: dict[tuple[str, str, str], SimulationResult] = {}

    def cached_result(
        self, spec: SimulationSpec, *, studio_id: str = "", game_id: str = ""
    ) -> SimulationResult | None:
        stored = self._cache.lookup(spec, studio_id=studio_id, game_id=game_id)
        if stored is None:
            return None
        with self._lock:
            result = self._results.get((studio_id, game_id, spec.digest))
        if result is None:
            return None
        if result.result_digest != stored.result_digest:
            raise SimulationRunnerError("result_cache_digest_mismatch")
        return replace(result, cached=True)

    def _sample_coordinates(self, spec: SimulationSpec) -> list[tuple[str, int, int, int, int]]:
        coordinates: list[tuple[str, int, int, int, int]] = []
        for seed_index in range(len(spec.seeds)):
            derived = spec.player_seeds(seed_index)
            slot = 0
            for profile_index in range(len(spec.profiles)):
                for member in range(spec.cohort_size):
                    coordinates.append(
                        (
                            sample_key(profile_index, member, seed_index),
                            profile_index,
                            member,
                            seed_index,
                            derived[slot],
                        )
                    )
                    slot += 1
        return coordinates

    def run(
        self,
        spec: SimulationSpec,
        *,
        studio_id: str,
        game_id: str,
        checkpoint_store: SimulationCheckpointStore | None = None,
        artifact_store: ArtifactStore | None = None,
        should_stop: Callable[[int], bool] | None = None,
        behavior: ModelBehavior | None = None,
        assertions: Sequence[Mapping[str, Any]] = (),
        checkpoint_interval: int = 1,
    ) -> SimulationResult:
        if not studio_id or not game_id:
            raise SimulationRunnerError("simulation_scope_required")
        if checkpoint_interval < 1:
            raise SimulationRunnerError("checkpoint_interval_invalid")
        model = behavior or ModelBehavior()
        cached = self.cached_result(spec, studio_id=studio_id, game_id=game_id)
        if cached is not None:
            return cached
        coordinates = self._sample_coordinates(spec)
        total = len(coordinates)
        checkpoint = checkpoint_store.load(spec.digest) if checkpoint_store is not None else None
        if checkpoint is not None and checkpoint.spec_digest != spec.digest:
            raise SimulationRunnerError("checkpoint_spec_mismatch")
        completed: dict[str, SampleOutcome] = {
            item.key: item for item in (checkpoint.outcomes if checkpoint else ())
        }
        known_keys = {coordinate[0] for coordinate in coordinates}
        if checkpoint is not None and set(completed) - known_keys:
            raise SimulationRunnerError("checkpoint_unknown_sample")
        pending_since_checkpoint = 0
        wall_started = time.perf_counter()
        cpu_started = time.process_time()
        tracemalloc.start()
        try:
            for key, profile_index, member, seed_index, seed in coordinates:
                if key in completed:
                    continue
                if should_stop is not None and should_stop(len(completed)):
                    snapshot = SimulationCheckpoint(
                        spec.digest,
                        tuple(sorted(completed)),
                        tuple(completed[item] for item in sorted(completed)),
                    )
                    if checkpoint_store is not None:
                        checkpoint_store.save(snapshot)
                    raise SimulationInterrupted(snapshot)
                outcome = simulate_sample(
                    spec,
                    profile_index,
                    member,
                    seed_index,
                    seed,
                    behavior=model,
                )
                if outcome.key != key:
                    raise SimulationRunnerError("sample_key_mismatch")
                completed[key] = outcome
                pending_since_checkpoint += 1
                if checkpoint_store is not None and (
                    pending_since_checkpoint >= checkpoint_interval or len(completed) == total
                ):
                    snapshot = SimulationCheckpoint(
                        spec.digest,
                        tuple(sorted(completed)),
                        tuple(completed[item] for item in sorted(completed)),
                    )
                    checkpoint_store.save(snapshot)
                    pending_since_checkpoint = 0
            current_memory, peak_memory = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        outcomes = tuple(completed[coordinate[0]] for coordinate in coordinates)
        aggregate = aggregate_samples(outcomes, spec)
        trace = sampled_trace(outcomes)
        environment: dict[str, Any] = {
            "runtime": "in-process deterministic runtime",
            "rng_algorithm": "pcg64-v1",
            "spec_digest": spec.digest,
            "behavior_digest": model.digest,
            "metrics": list(aggregate["metrics"]),
            "profiles": list(aggregate["profile_kinds"]),
            "seeds": list(spec.seeds),
        }
        result_digest = hashlib.sha256(
            canonical_bytes(
                {
                    "spec_digest": spec.digest,
                    "behavior_digest": model.digest,
                    "aggregate": aggregate,
                    "sampled_trace": list(trace),
                    "environment": environment,
                }
            )
        ).hexdigest()
        wall_seconds = time.perf_counter() - wall_started
        cpu_seconds = time.process_time() - cpu_started
        estimated_cost = min(
            Decimal(str(spec.budget.cost_usd_cap)),
            Decimal(str(wall_seconds)) * Decimal("0.00001")
            + Decimal(str(cpu_seconds)) * Decimal("0.00002"),
        )
        runtime: dict[str, Any] = {
            "wall_clock_microseconds": int(wall_seconds * 1_000_000),
            "cpu_microseconds": int(cpu_seconds * 1_000_000),
            "peak_memory_bytes": int(peak_memory),
            "sampled_memory_bytes": int(current_memory),
            "estimated_cost_usd": decimal_text(estimated_cost),
            "budget_cpu_seconds": spec.budget.cpu_seconds,
            "budget_memory_mb": spec.budget.memory_mb,
            "budget_wall_clock_seconds": spec.budget.wall_clock_seconds,
            "budget_cost_usd_cap": decimal_text(Decimal(str(spec.budget.cost_usd_cap))),
            "within_cpu_budget": cpu_seconds <= spec.budget.cpu_seconds,
            "within_memory_budget": peak_memory <= spec.budget.memory_mb * 1024 * 1024,
            "within_wall_budget": wall_seconds <= spec.budget.wall_clock_seconds,
            "within_cost_budget": estimated_cost <= Decimal(str(spec.budget.cost_usd_cap)),
        }
        if not (
            runtime["within_cpu_budget"]
            and runtime["within_memory_budget"]
            and runtime["within_wall_budget"]
            and runtime["within_cost_budget"]
        ):
            raise SimulationError("simulation_budget_exceeded")
        payloads = _artifact_payloads(spec, aggregate, trace, environment, outcomes, assertions)
        artifacts: dict[str, dict[str, str]] = {}
        object_keys: dict[str, str] = {}
        spec_keys = spec.artifact_keys(studio_id, game_id)
        for kind, payload in payloads.items():
            payload_digest = digest_bytes(payload)
            key = (
                artifact_store.put(
                    studio_id=studio_id,
                    game_id=game_id,
                    artifact_type=kind,
                    digest=payload_digest,
                    payload=payload,
                )
                if artifact_store is not None
                else object_key(studio_id, game_id, kind, payload_digest)
            )
            object_keys[kind] = key
            artifacts[kind] = {
                "digest": payload_digest,
                "key": key,
                "spec_key": spec_keys[kind],
            }
        result = SimulationResult(
            spec.digest,
            result_digest,
            model.digest,
            "completed",
            len(outcomes),
            total,
            aggregate,
            trace,
            environment,
            runtime,
            artifacts,
        )
        stored = StoredResult(
            spec.digest, result_digest, object_keys, studio_id=studio_id, game_id=game_id
        )
        try:
            self._cache.store(stored)
        except SimulationError:
            existing = self._cache.lookup(spec, studio_id=studio_id, game_id=game_id)
            if existing is None or existing.result_digest != result_digest:
                raise
        with self._lock:
            self._results[(studio_id, game_id, spec.digest)] = result
        return result
