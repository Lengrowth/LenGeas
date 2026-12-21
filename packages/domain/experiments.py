"""Deterministic experiments: HMAC assignment, exposures, guardrails, analysis."""

from __future__ import annotations

import hashlib
import hmac
import threading
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any

from packages.domain.ids import new_uuid7
from packages.runtime.src.lengeas_runtime.serialization import canonical_bytes

EXPERIMENT_STATUSES = ("draft", "running", "stopped", "closed", "decided")
GUARDRAIL_COMPARATORS = ("<=", ">=", "<", ">", "==")
DECISIONS = ("ship", "iterate", "stop", "no_change", "rollback")
SRM_TOLERANCE = Decimal("0.05")
_PRECISION = Decimal("0.000001")


class ExperimentError(ValueError):
    """An experiment violated its assignment, exposure, guardrail, or decision contract."""


def _q(value: Decimal) -> str:
    if value == 0:
        return "0"
    rounded = value.quantize(_PRECISION, rounding=ROUND_HALF_EVEN).normalize()
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"-0", ""} else text


def _decimal(value: Any, code: str) -> Decimal:
    try:
        if isinstance(value, bool):
            raise ExperimentError(code)
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ExperimentError(code) from error
    if not parsed.is_finite():
        raise ExperimentError(code)
    return parsed


def _aware(value: datetime, code: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ExperimentError(code)
    return value.astimezone(UTC)


def _actor_kind(actor: Any) -> str:
    kind = getattr(actor, "actor_kind", None)
    if kind is not None:
        return str(kind)
    kind = getattr(actor, "kind", None)
    if kind is not None:
        value = getattr(kind, "value", kind)
        return str(value)
    return "unknown"


def _actor_id(actor: Any) -> str:
    if isinstance(actor, str):
        return actor
    return str(getattr(actor, "actor_id", "") or getattr(actor, "id", "") or "unknown-actor")


@dataclass(frozen=True, slots=True)
class Variant:
    name: str
    weight: int
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name or len(self.name) > 64:
            raise ExperimentError("experiment_variant_name_invalid")
        if isinstance(self.weight, bool) or self.weight < 1:
            raise ExperimentError("experiment_variant_weight_invalid")
        object.__setattr__(self, "payload", dict(self.payload))

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "weight": self.weight, "payload": dict(self.payload)}


@dataclass(frozen=True, slots=True)
class Guardrail:
    metric: str
    comparator: str
    threshold: Decimal

    def __post_init__(self) -> None:
        if not self.metric:
            raise ExperimentError("experiment_guardrail_metric_required")
        if self.comparator not in GUARDRAIL_COMPARATORS:
            raise ExperimentError("experiment_guardrail_comparator_invalid")
        object.__setattr__(
            self, "threshold", _decimal(self.threshold, "experiment_guardrail_threshold_invalid")
        )

    def breached(self, value: Decimal) -> bool:
        if self.comparator == "<=":
            return value > self.threshold
        if self.comparator == ">=":
            return value < self.threshold
        if self.comparator == "<":
            return value >= self.threshold
        if self.comparator == ">":
            return value <= self.threshold
        return value != self.threshold

    def as_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "comparator": self.comparator,
            "threshold": _q(self.threshold),
        }


@dataclass(frozen=True, slots=True)
class Experiment:
    experiment_id: str
    hypothesis: str
    owner: str
    studio_id: str
    game_id: str
    eligible_population: Mapping[str, Any]
    layer: str
    variants: tuple[Variant, ...]
    metrics: tuple[str, ...]
    guardrails: tuple[Guardrail, ...]
    start_at: datetime
    end_at: datetime
    minimum_sample: int
    analysis_plan: Mapping[str, Any]
    decision_rule: Mapping[str, Any]
    schema_fields: tuple[str, ...] = ()
    secret_version: int = 1
    exposure_window_seconds: int = 86_400
    status: str = "draft"
    stop_reason: str = ""
    stopped_by: str = ""
    stopped_at: datetime | None = None
    closed_at: datetime | None = None
    decision: Mapping[str, Any] | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.experiment_id or len(self.experiment_id) > 128:
            raise ExperimentError("experiment_id_invalid")
        if not self.hypothesis or not self.owner:
            raise ExperimentError("experiment_hypothesis_owner_required")
        if not self.studio_id or not self.game_id or not self.layer:
            raise ExperimentError("experiment_scope_required")
        if not isinstance(self.eligible_population, Mapping) or not self.eligible_population:
            raise ExperimentError("experiment_eligible_population_required")
        if len(self.variants) < 2:
            raise ExperimentError("experiment_variants_required")
        if len({variant.name for variant in self.variants}) != len(self.variants):
            raise ExperimentError("experiment_variant_duplicate")
        if not self.metrics or len(set(self.metrics)) != len(self.metrics):
            raise ExperimentError("experiment_metrics_invalid")
        if any(not metric for metric in self.metrics):
            raise ExperimentError("experiment_metrics_invalid")
        if not self.analysis_plan or not self.decision_rule:
            raise ExperimentError("experiment_plan_required")
        if isinstance(self.minimum_sample, bool) or self.minimum_sample < 1:
            raise ExperimentError("experiment_minimum_sample_invalid")
        if self.secret_version < 1:
            raise ExperimentError("experiment_secret_version_invalid")
        if self.exposure_window_seconds < 1:
            raise ExperimentError("experiment_exposure_window_invalid")
        if self.status not in EXPERIMENT_STATUSES:
            raise ExperimentError("experiment_status_invalid")
        start = _aware(self.start_at, "experiment_window_invalid")
        end = _aware(self.end_at, "experiment_window_invalid")
        if start >= end:
            raise ExperimentError("experiment_window_invalid")
        object.__setattr__(self, "start_at", start)
        object.__setattr__(self, "end_at", end)
        declared = set(self.schema_fields)
        for variant in self.variants:
            if not set(variant.payload) <= declared:
                raise ExperimentError("experiment_variant_field_undeclared")
        if self.decision is not None:
            object.__setattr__(self, "decision", dict(self.decision))

    @property
    def total_weight(self) -> int:
        return sum(variant.weight for variant in self.variants)

    def allocation(self) -> dict[str, int]:
        return {variant.name: variant.weight for variant in self.variants}

    def variant(self, name: str) -> Variant:
        for variant in self.variants:
            if variant.name == name:
                return variant
        raise ExperimentError("experiment_variant_not_found")

    def as_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "hypothesis": self.hypothesis,
            "owner": self.owner,
            "studio_id": self.studio_id,
            "game_id": self.game_id,
            "eligible_population": dict(self.eligible_population),
            "layer": self.layer,
            "variants": [variant.as_dict() for variant in self.variants],
            "metrics": list(self.metrics),
            "guardrails": [guardrail.as_dict() for guardrail in self.guardrails],
            "start_at": self.start_at.isoformat(),
            "end_at": self.end_at.isoformat(),
            "minimum_sample": self.minimum_sample,
            "analysis_plan": dict(self.analysis_plan),
            "decision_rule": dict(self.decision_rule),
            "schema_fields": list(self.schema_fields),
            "secret_version": self.secret_version,
            "exposure_window_seconds": self.exposure_window_seconds,
            "status": self.status,
            "stop_reason": self.stop_reason,
            "stopped_by": self.stopped_by,
            "stopped_at": self.stopped_at.isoformat() if self.stopped_at else None,
            "closed_at": self.closed_at.isoformat() if self.closed_at else None,
            "decision": dict(self.decision) if self.decision is not None else None,
            "decided_by": self.decided_by,
            "decided_at": self.decided_at.isoformat() if self.decided_at else None,
        }


@dataclass(frozen=True, slots=True)
class Assignment:
    experiment_id: str
    player_id: str
    variant: str
    bucket: int
    secret_version: int
    layer: str
    assigned_at: datetime
    eligibility_snapshot: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "player_id": self.player_id,
            "variant": self.variant,
            "bucket": self.bucket,
            "secret_version": self.secret_version,
            "layer": self.layer,
            "assigned_at": self.assigned_at.isoformat(),
            "eligibility_snapshot": dict(self.eligibility_snapshot),
        }


@dataclass(frozen=True, slots=True)
class Exposure:
    experiment_id: str
    player_id: str
    variant: str
    layer: str
    exposed_at: datetime
    assignment_secret_version: int
    late: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "player_id": self.player_id,
            "variant": self.variant,
            "layer": self.layer,
            "exposed_at": self.exposed_at.isoformat(),
            "assignment_secret_version": self.assignment_secret_version,
            "late": self.late,
        }


@dataclass(frozen=True, slots=True)
class Outcome:
    experiment_id: str
    player_id: str
    metric: str
    value: str
    occurred_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "player_id": self.player_id,
            "metric": self.metric,
            "value": self.value,
            "occurred_at": self.occurred_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class GuardrailBreach:
    experiment_id: str
    metric: str
    comparator: str
    threshold: str
    observed: str
    action: str = "stopped"

    def as_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "metric": self.metric,
            "comparator": self.comparator,
            "threshold": self.threshold,
            "observed": self.observed,
            "action": self.action,
        }


@dataclass(frozen=True, slots=True)
class SampleRatioResult:
    counts: Mapping[str, int]
    expected: Mapping[str, str]
    chi_square: str
    max_deviation: str
    mismatch: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "counts": dict(self.counts),
            "expected": dict(self.expected),
            "chi_square": self.chi_square,
            "max_deviation": self.max_deviation,
            "mismatch": self.mismatch,
        }


class SecretStore:
    """Stored versioned HMAC secrets; rotation never deletes old versions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._secrets: dict[int, bytes] = {}
        self._current = 0

    def add_version(self, version: int, secret: bytes | str) -> None:
        if isinstance(version, bool) or version < 1:
            raise ExperimentError("experiment_secret_version_invalid")
        material = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
        if len(material) < 16:
            raise ExperimentError("experiment_secret_too_short")
        with self._lock:
            existing = self._secrets.get(version)
            if existing is not None and existing != material:
                raise ExperimentError("experiment_secret_version_conflict")
            self._secrets[version] = material
            if version > self._current:
                self._current = version

    def rotate(self, secret: bytes | str) -> int:
        with self._lock:
            version = self._current + 1
        self.add_version(version, secret)
        return version

    def secret(self, version: int) -> bytes:
        with self._lock:
            material = self._secrets.get(version)
        if material is None:
            raise ExperimentError("experiment_secret_version_missing")
        return material

    @property
    def current_version(self) -> int:
        with self._lock:
            return self._current

    def versions(self) -> tuple[int, ...]:
        with self._lock:
            return tuple(sorted(self._secrets))


def hmac_bucket(experiment_id: str, player_id: str, secret: bytes) -> int:
    digest = hmac.new(secret, f"{experiment_id}:{player_id}".encode(), hashlib.sha256).digest()
    return int.from_bytes(digest[:8], "big") % 10_000


def assign_variant(experiment: Experiment, player_id: str, *, secret: bytes) -> tuple[str, int]:
    """Pure deterministic HMAC-SHA256 bucket assignment over weighted variants."""
    if not player_id:
        raise ExperimentError("experiment_player_required")
    bucket = hmac_bucket(experiment.experiment_id, player_id, secret)
    total = experiment.total_weight
    cumulative = 0
    for variant in experiment.variants:
        cumulative += variant.weight
        if bucket < (cumulative * 10_000) // total:
            return variant.name, bucket
    return experiment.variants[-1].name, bucket


def sample_ratio_check(
    counts: Mapping[str, int],
    weights: Mapping[str, int],
    *,
    tolerance: Decimal = SRM_TOLERANCE,
) -> SampleRatioResult:
    total_count = sum(counts.values())
    total_weight = sum(weights.values())
    if total_count <= 0 or total_weight <= 0:
        raise ExperimentError("experiment_sample_ratio_invalid")
    expected: dict[str, str] = {}
    chi_square = Decimal(0)
    max_deviation = Decimal(0)
    for variant, weight in sorted(weights.items()):
        observed = Decimal(counts.get(variant, 0))
        expected_value = Decimal(total_count) * Decimal(weight) / Decimal(total_weight)
        expected[variant] = _q(expected_value)
        if expected_value > 0:
            chi_square += (observed - expected_value) ** 2 / expected_value
            deviation = abs(observed - expected_value) / expected_value
            if deviation > max_deviation:
                max_deviation = deviation
    critical = {
        1: Decimal("3.84"),
        2: Decimal("5.99"),
        3: Decimal("7.81"),
        4: Decimal("9.49"),
        5: Decimal("11.07"),
    }.get(max(1, len(weights) - 1), Decimal("12.59"))
    mismatch = chi_square > critical and max_deviation > tolerance
    return SampleRatioResult(
        {variant: int(counts.get(variant, 0)) for variant in sorted(weights)},
        expected,
        _q(chi_square),
        _q(max_deviation),
        mismatch,
    )


def _summarize_values(values: Sequence[Decimal]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "mean": "0", "sum": "0", "stddev": "0", "min": "0", "max": "0"}
    count = Decimal(len(values))
    total = sum(values, Decimal(0))
    mean = total / count
    variance = sum(((value - mean) ** 2 for value in values), Decimal(0)) / count
    return {
        "count": len(values),
        "mean": _q(mean),
        "sum": _q(total),
        "stddev": _q(variance.sqrt()),
        "min": _q(min(values)),
        "max": _q(max(values)),
    }


class ExperimentService:
    """In-memory experiment service; production persistence uses Mongo adapters."""

    def __init__(
        self,
        secrets: SecretStore,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._secrets = secrets
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._experiments: dict[str, Experiment] = {}
        self._assignments: dict[tuple[str, str], Assignment] = {}
        self._exposures: dict[tuple[str, str], Exposure] = {}
        self._outcomes: list[Outcome] = []
        self._events: list[dict[str, Any]] = []

    def now(self) -> datetime:
        return self._clock()

    def _emit(
        self,
        event_type: str,
        experiment: Experiment,
        *,
        player_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        self._events.append(
            {
                "event_id": new_uuid7(),
                "type": event_type,
                "experiment_id": experiment.experiment_id,
                "studio_id": experiment.studio_id,
                "game_id": experiment.game_id,
                "player_id": player_id,
                "occurred_at": (now or self.now()).isoformat(),
                **dict(detail or {}),
            }
        )

    def create(self, experiment: Experiment, *, now: datetime | None = None) -> Experiment:
        with self._lock:
            if experiment.experiment_id in self._experiments:
                raise ExperimentError("experiment_exists")
            for existing in self._experiments.values():
                if (
                    existing.studio_id == experiment.studio_id
                    and existing.game_id == experiment.game_id
                    and existing.layer == experiment.layer
                    and existing.status not in {"closed", "decided"}
                    and existing.start_at < experiment.end_at
                    and experiment.start_at < existing.end_at
                ):
                    raise ExperimentError("experiment_layer_conflict")
            stored = replace(experiment, status="draft")
            self._experiments[stored.experiment_id] = stored
            self._emit("experiment.created.v1", stored, now=now)
            return stored

    def experiment(self, experiment_id: str) -> Experiment:
        with self._lock:
            found = self._experiments.get(experiment_id)
        if found is None:
            raise ExperimentError("experiment_not_found")
        return found

    def experiments(self) -> tuple[Experiment, ...]:
        with self._lock:
            return tuple(self._experiments.values())

    def start(self, experiment_id: str, *, actor: Any, now: datetime | None = None) -> Experiment:
        with self._lock:
            experiment = self.experiment(experiment_id)
            if experiment.status != "draft":
                raise ExperimentError("experiment_transition_invalid")
            updated = replace(experiment, status="running")
            self._experiments[experiment_id] = updated
            self._emit(
                "experiment.started.v1",
                updated,
                detail={"actor": _actor_id(actor)},
                now=now,
            )
            return updated

    def stop(
        self,
        experiment_id: str,
        *,
        actor: Any,
        reason: str,
        automatic: bool = False,
        now: datetime | None = None,
    ) -> Experiment:
        if not reason:
            raise ExperimentError("experiment_stop_reason_required")
        with self._lock:
            experiment = self.experiment(experiment_id)
            if experiment.status == "stopped":
                return experiment
            if experiment.status not in {"draft", "running"}:
                raise ExperimentError("experiment_transition_invalid")
            clock = _aware(now or self.now(), "experiment_time_invalid")
            updated = replace(
                experiment,
                status="stopped",
                stop_reason=reason,
                stopped_by="guardrail_automation" if automatic else _actor_id(actor),
                stopped_at=clock,
            )
            self._experiments[experiment_id] = updated
            self._emit(
                "experiment.stopped.v1",
                updated,
                detail={
                    "reason": reason,
                    "actor": updated.stopped_by,
                    "automatic": automatic,
                },
                now=clock,
            )
            return updated

    def close(self, experiment_id: str, *, actor: Any, now: datetime | None = None) -> Experiment:
        with self._lock:
            experiment = self.experiment(experiment_id)
            if experiment.status == "closed":
                return experiment
            if experiment.status not in {"running", "stopped"}:
                raise ExperimentError("experiment_transition_invalid")
            clock = _aware(now or self.now(), "experiment_time_invalid")
            updated = replace(experiment, status="closed", closed_at=clock)
            self._experiments[experiment_id] = updated
            self._emit(
                "experiment.closed.v1",
                updated,
                detail={"actor": _actor_id(actor)},
                now=clock,
            )
            return updated

    def decide(
        self,
        experiment_id: str,
        decision: Mapping[str, Any] | str,
        *,
        actor: Any,
        now: datetime | None = None,
    ) -> Experiment:
        if _actor_kind(actor) != "account":
            raise ExperimentError("experiment_decision_requires_owner")
        payload: dict[str, Any] = (
            {"decision": decision} if isinstance(decision, str) else dict(decision)
        )
        if not payload or payload.get("decision") not in DECISIONS:
            raise ExperimentError("experiment_decision_invalid")
        with self._lock:
            experiment = self.experiment(experiment_id)
            if experiment.status == "decided":
                raise ExperimentError("experiment_decision_already_recorded")
            if experiment.status == "draft":
                raise ExperimentError("experiment_transition_invalid")
            clock = _aware(now or self.now(), "experiment_time_invalid")
            updated = replace(
                experiment,
                status="decided",
                decision=payload,
                decided_by=_actor_id(actor),
                decided_at=clock,
            )
            self._experiments[experiment_id] = updated
            self._emit(
                "experiment.decided.v1",
                updated,
                detail={"decision": payload.get("decision"), "actor": _actor_id(actor)},
                now=clock,
            )
            return updated

    @staticmethod
    def _eligible(experiment: Experiment, player_id: str) -> bool:
        population = experiment.eligible_population
        allowed = population.get("player_ids")
        if isinstance(allowed, (list, tuple, set, frozenset)) and player_id not in allowed:
            return False
        excluded = population.get("exclude_player_ids")
        if isinstance(excluded, (list, tuple, set, frozenset)) and player_id in excluded:
            return False
        return True

    def _layer_conflict(self, experiment: Experiment, player_id: str) -> bool:
        for other_experiment_id, other_player in self._assignments:
            if other_player != player_id or other_experiment_id == experiment.experiment_id:
                continue
            other = self._experiments.get(other_experiment_id)
            if other is None:
                continue
            if (
                other.studio_id == experiment.studio_id
                and other.game_id == experiment.game_id
                and other.layer == experiment.layer
                and other.status == "running"
                and other.start_at < experiment.end_at
                and experiment.start_at < other.end_at
            ):
                return True
        return False

    def assign(
        self,
        experiment_id: str,
        player_id: str,
        *,
        now: datetime | None = None,
        context: Mapping[str, Any] | None = None,
        secret_version: int | None = None,
    ) -> Assignment | None:
        with self._lock:
            experiment = self.experiment(experiment_id)
            if experiment.status != "running":
                raise ExperimentError("experiment_not_running")
            clock = _aware(now or self.now(), "experiment_time_invalid")
            if not experiment.start_at <= clock < experiment.end_at:
                raise ExperimentError("experiment_window_closed")
            existing = self._assignments.get((experiment_id, player_id))
            if existing is not None:
                return existing
            if not self._eligible(experiment, player_id):
                return None
            if self._layer_conflict(experiment, player_id):
                return None
            version = (
                secret_version if secret_version is not None else self._secrets.current_version
            )
            if version < 1:
                raise ExperimentError("experiment_secret_version_invalid")
            secret = self._secrets.secret(version)
            variant_name, bucket = assign_variant(experiment, player_id, secret=secret)
            assignment = Assignment(
                experiment_id,
                player_id,
                variant_name,
                bucket,
                version,
                experiment.layer,
                clock,
                dict(context or {}),
            )
            self._assignments[(experiment_id, player_id)] = assignment
            self._emit(
                "experiment.assigned.v1",
                experiment,
                player_id=player_id,
                detail={
                    "variant": variant_name,
                    "bucket": bucket,
                    "secret_version": version,
                },
                now=clock,
            )
            return assignment

    def assignment(self, experiment_id: str, player_id: str) -> Assignment | None:
        with self._lock:
            return self._assignments.get((experiment_id, player_id))

    def assignments(self, experiment_id: str) -> tuple[Assignment, ...]:
        with self._lock:
            return tuple(
                assignment
                for (experiment, _), assignment in self._assignments.items()
                if experiment == experiment_id
            )

    def rebucket(
        self, experiment_id: str, secret_version: int, *, now: datetime | None = None
    ) -> int:
        """Recompute unexposed assignments under a rotated key; exposed stay locked."""
        with self._lock:
            experiment = self.experiment(experiment_id)
            if experiment.status != "running":
                raise ExperimentError("experiment_transition_invalid")
            secret = self._secrets.secret(secret_version)
            changed = 0
            for key, assignment in list(self._assignments.items()):
                if key[0] != experiment_id:
                    continue
                if (experiment_id, key[1]) in self._exposures:
                    continue
                variant_name, bucket = assign_variant(experiment, key[1], secret=secret)
                if variant_name != assignment.variant or bucket != assignment.bucket:
                    changed += 1
                updated = replace(
                    assignment,
                    variant=variant_name,
                    bucket=bucket,
                    secret_version=secret_version,
                )
                self._assignments[key] = updated
                self._emit(
                    "experiment.assigned.v1",
                    experiment,
                    player_id=key[1],
                    detail={
                        "variant": variant_name,
                        "bucket": bucket,
                        "secret_version": secret_version,
                        "rebucket": True,
                    },
                    now=now,
                )
            return changed

    def record_exposure(
        self,
        experiment_id: str,
        player_id: str,
        *,
        observed_variant: str | None = None,
        observed_fields: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> Exposure:
        with self._lock:
            experiment = self.experiment(experiment_id)
            assignment = self._assignments.get((experiment_id, player_id))
            if assignment is None:
                raise ExperimentError("experiment_assignment_required")
            if observed_variant is not None and observed_variant != assignment.variant:
                raise ExperimentError("experiment_variant_mismatch")
            if observed_fields is not None and not set(observed_fields) <= set(
                experiment.schema_fields
            ):
                raise ExperimentError("experiment_field_undeclared")
            existing = self._exposures.get((experiment_id, player_id))
            if existing is not None:
                return existing
            clock = _aware(now or self.now(), "experiment_time_invalid")
            stopped_at = experiment.stopped_at or experiment.closed_at
            late = (
                clock > experiment.end_at
                or clock
                > assignment.assigned_at + timedelta(seconds=experiment.exposure_window_seconds)
                or (
                    experiment.status in {"stopped", "closed", "decided"}
                    and stopped_at is not None
                    and clock > stopped_at
                )
            )
            exposure = Exposure(
                experiment_id,
                player_id,
                assignment.variant,
                assignment.layer,
                clock,
                assignment.secret_version,
                late,
            )
            self._exposures[(experiment_id, player_id)] = exposure
            self._emit(
                "experiment.exposed.v1",
                experiment,
                player_id=player_id,
                detail={
                    "variant": assignment.variant,
                    "layer": assignment.layer,
                    "late": late,
                },
                now=clock,
            )
            return exposure

    def exposure(self, experiment_id: str, player_id: str) -> Exposure | None:
        with self._lock:
            return self._exposures.get((experiment_id, player_id))

    def exposures(self, experiment_id: str) -> tuple[Exposure, ...]:
        with self._lock:
            return tuple(
                exposure
                for (experiment, _), exposure in self._exposures.items()
                if experiment == experiment_id
            )

    def record_outcome(
        self,
        experiment_id: str,
        player_id: str,
        metric: str,
        value: Decimal | int | str,
        *,
        now: datetime | None = None,
    ) -> Outcome:
        with self._lock:
            experiment = self.experiment(experiment_id)
            if metric not in experiment.metrics and not any(
                guardrail.metric == metric for guardrail in experiment.guardrails
            ):
                raise ExperimentError("experiment_metric_not_registered")
            assignment = self._assignments.get((experiment_id, player_id))
            if assignment is None:
                raise ExperimentError("experiment_assignment_required")
            if (experiment_id, player_id) not in self._exposures:
                raise ExperimentError("experiment_exposure_required")
            clock = _aware(now or self.now(), "experiment_time_invalid")
            outcome = Outcome(
                experiment_id,
                player_id,
                metric,
                _q(_decimal(value, "experiment_outcome_value_invalid")),
                clock,
            )
            self._outcomes.append(outcome)
            return outcome

    def outcomes(self, experiment_id: str) -> tuple[Outcome, ...]:
        with self._lock:
            return tuple(
                outcome for outcome in self._outcomes if outcome.experiment_id == experiment_id
            )

    def evaluate_guardrails(
        self,
        experiment_id: str,
        metrics: Mapping[str, Decimal | int | str],
        *,
        now: datetime | None = None,
        actor: Any = "guardrail_automation",
    ) -> tuple[GuardrailBreach, ...]:
        breaches: list[GuardrailBreach] = []
        with self._lock:
            experiment = self.experiment(experiment_id)
            for guardrail in experiment.guardrails:
                if guardrail.metric not in metrics:
                    continue
                observed = _decimal(metrics[guardrail.metric], "experiment_guardrail_value_invalid")
                if guardrail.breached(observed):
                    breaches.append(
                        GuardrailBreach(
                            experiment_id,
                            guardrail.metric,
                            guardrail.comparator,
                            _q(guardrail.threshold),
                            _q(observed),
                        )
                    )
                    self._emit(
                        "experiment.guardrail_breached.v1",
                        experiment,
                        detail={
                            "metric": guardrail.metric,
                            "comparator": guardrail.comparator,
                            "threshold": _q(guardrail.threshold),
                            "observed": _q(observed),
                        },
                        now=now,
                    )
            if breaches and experiment.status == "running":
                first = breaches[0]
                self.stop(
                    experiment_id,
                    actor=actor,
                    reason=f"guardrail_breach:{first.metric}",
                    automatic=True,
                    now=now,
                )
        return tuple(breaches)

    def analysis(
        self,
        experiment_id: str,
        *,
        data_quality_invalid: bool = False,
        data_quality_reason: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            experiment = self.experiment(experiment_id)
            exposures = self.exposures(experiment_id)
            assignments = {
                assignment.player_id: assignment for assignment in self.assignments(experiment_id)
            }
            outcomes = self.outcomes(experiment_id)
            late_exposures = sum(1 for exposure in exposures if exposure.late)
            valid_exposures = [exposure for exposure in exposures if not exposure.late]
            counts = Counter(exposure.variant for exposure in valid_exposures)
            weights = experiment.allocation()
            if valid_exposures:
                ratio = sample_ratio_check(counts, weights)
            else:
                ratio = SampleRatioResult(
                    {variant: 0 for variant in sorted(weights)},
                    {variant: "0" for variant in sorted(weights)},
                    "0",
                    "0",
                    False,
                )
            variant_metrics: dict[str, dict[str, Any]] = {}
            for variant in experiment.variants:
                exposed_players = {
                    exposure.player_id
                    for exposure in valid_exposures
                    if exposure.variant == variant.name
                }
                metrics: dict[str, Any] = {}
                for metric in sorted({*experiment.metrics}):
                    values = [
                        _decimal(outcome.value, "experiment_outcome_value_invalid")
                        for outcome in outcomes
                        if outcome.metric == metric
                        and outcome.player_id in exposed_players
                        and assignments.get(outcome.player_id) is not None
                    ]
                    metrics[metric] = _summarize_values(values)
                variant_metrics[variant.name] = {
                    "sample_count": len(exposed_players),
                    "metrics": metrics,
                }
            primary_metric = str(
                experiment.analysis_plan.get(
                    "primary_metric",
                    experiment.metrics[0] if experiment.metrics else "",
                )
            )
            variant_names = [variant.name for variant in experiment.variants]
            control_name = "control" if "control" in variant_names else variant_names[0]
            treatment_name = next(
                (name for name in variant_names if name != control_name), control_name
            )
            control_section = variant_metrics[control_name]["metrics"].get(primary_metric, {})
            treatment_section = variant_metrics[treatment_name]["metrics"].get(primary_metric, {})
            control_mean = _decimal(
                control_section.get("mean", "0") if isinstance(control_section, Mapping) else "0",
                "experiment_analysis_invalid",
            )
            treatment_mean = _decimal(
                treatment_section.get("mean", "0")
                if isinstance(treatment_section, Mapping)
                else "0",
                "experiment_analysis_invalid",
            )
            lift = (
                (treatment_mean - control_mean) / abs(control_mean)
                if control_mean != 0
                else Decimal(0)
            )
            total_valid = sum(counts.values())
            valid = (
                not ratio.mismatch
                and not data_quality_invalid
                and late_exposures == 0
                and total_valid >= experiment.minimum_sample
            )
            recommendation = "insufficient_data"
            if valid:
                direction = str(experiment.decision_rule.get("direction", "increase"))
                minimum_lift = _decimal(
                    experiment.decision_rule.get("minimum_lift", "0"),
                    "experiment_decision_rule_invalid",
                )
                positive = (
                    lift >= minimum_lift if direction == "increase" else -lift >= minimum_lift
                )
                recommendation = "ship" if positive else "iterate"
            payload = {
                "experiment_id": experiment_id,
                "status": experiment.status,
                "primary_metric": primary_metric,
                "control": control_name,
                "treatment": treatment_name,
                "lift": _q(lift),
                "sample_ratio": ratio.as_dict(),
                "variants": variant_metrics,
                "total_exposures": len(exposures),
                "late_exposures": late_exposures,
                "data_quality_invalid": data_quality_invalid,
                "data_quality_reason": data_quality_reason,
                "valid": valid,
                "recommendation": recommendation,
                "decision": dict(experiment.decision) if experiment.decision is not None else None,
                "decided_by": experiment.decided_by,
            }
            payload["digest"] = hashlib.sha256(canonical_bytes(payload)).hexdigest()
            return payload

    def events(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(event) for event in self._events)
