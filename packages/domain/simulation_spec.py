"""Simulation run specifications: pinned inputs, profiles, seeds, budgets.

A run specification pins definition digest, engine and package digests,
save schema, synthetic cohort, strategy version, session schedule,
network/payment/ad behavior, requested metrics, seed set, and budgets.
Identical specifications share one content-addressed cache key and must
return the stored result unless `force_recompute` is authorized; the
spec digest makes that address explicit and reproducible.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from packages.runtime.src.lengeas_runtime.serialization import canonical_bytes

PROFILE_KINDS = (
    "casual",
    "regular",
    "heavy",
    "no_spend",
    "rewarded_ad",
    "purchaser",
    "completionist",
    "optimizer",
    "churn_risk",
    "offline_heavy",
    "adversarial",
)
REQUIRED_METRICS = (
    "time_to_first_action",
    "time_to_first_upgrade",
    "time_to_first_unlock",
    "time_to_first_content_node",
    "time_to_session_end",
    "time_to_first_prestige",
    "milestone_percentiles",
    "milestone_completion_rate",
    "resource_faucet",
    "resource_sink",
    "resource_balance",
    "inflation",
    "stranded_value",
    "affordability",
    "wait_time",
    "dead_end",
    "difficulty_wall",
    "quest_pacing",
    "achievement_pacing",
    "session_count",
    "session_duration",
    "return_timing",
    "ad_opportunities",
    "offer_exposure",
    "purchase_value_distribution",
    "paywall_detection",
    "action_denial",
    "overflow",
    "timer_backlog",
    "state_size_growth",
    "cpu_time_per_simulated_hour",
    "memory_per_simulated_hour",
    "events_per_simulated_hour",
    "effects_per_simulated_hour",
    "persisted_bytes_per_simulated_hour",
)
ARTIFACT_KINDS = ("inputs", "logs", "aggregate", "sampled_trace", "environment", "assertions")


class SimulationError(ValueError):
    """A simulation specification violated its pinning or budget contract."""


def _decimal_text(value: float) -> str:
    """Normalized decimal string (docs/04): floats never enter canonical bytes."""
    from decimal import Decimal

    normalized = Decimal(str(value)).normalize()
    text = format(normalized, "f")
    return "0" if text in {"-0", "0"} else text


@dataclass(frozen=True, slots=True)
class SyntheticProfile:
    """A deterministic strategy profile: visible state and declared goals only.

    Strategies select actions from visible state; they never read hidden
    future rewards. The declared parameters bound the runner's behavior
    so a cohort reproduces byte-for-byte from the same seed.
    """

    kind: str
    sessions_per_day: int
    session_length_minutes: int
    action_gap_seconds: int
    spend_probability: float
    rewarded_ad_probability: float
    offline_probability: float
    goal: str
    description: str = ""

    def __post_init__(self) -> None:
        if self.kind not in PROFILE_KINDS:
            raise SimulationError("profile_kind_invalid")
        if self.sessions_per_day < 1 or self.session_length_minutes < 1:
            raise SimulationError("profile_schedule_invalid")
        if self.action_gap_seconds < 0:
            raise SimulationError("profile_gap_invalid")
        for probability_name in (
            "spend_probability",
            "rewarded_ad_probability",
            "offline_probability",
        ):
            value = getattr(self, probability_name)
            if not 0.0 <= value <= 1.0:
                raise SimulationError("profile_probability_invalid")
        if not self.goal:
            raise SimulationError("profile_goal_required")

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "sessions_per_day": self.sessions_per_day,
            "session_length_minutes": self.session_length_minutes,
            "action_gap_seconds": self.action_gap_seconds,
            "spend_probability": self.spend_probability,
            "rewarded_ad_probability": self.rewarded_ad_probability,
            "offline_probability": self.offline_probability,
            "goal": self.goal,
            "description": self.description,
        }


def default_profile_catalog() -> tuple[SyntheticProfile, ...]:
    """The documented v1 deterministic strategies (docs/12)."""
    return (
        SyntheticProfile("casual", 1, 12, 60, 0.0, 0.05, 0.10, "relaxed_progress"),
        SyntheticProfile("regular", 2, 20, 30, 0.02, 0.15, 0.05, "steady_progress"),
        SyntheticProfile("heavy", 4, 45, 15, 0.05, 0.30, 0.02, "maximize_output"),
        SyntheticProfile("no_spend", 2, 25, 30, 0.0, 0.0, 0.05, "free_progress"),
        SyntheticProfile("rewarded_ad", 3, 25, 25, 0.0, 0.90, 0.05, "ad_funded_progress"),
        SyntheticProfile("purchaser", 2, 20, 30, 0.80, 0.10, 0.02, "buy_convenience"),
        SyntheticProfile("completionist", 3, 40, 20, 0.10, 0.20, 0.02, "complete_everything"),
        SyntheticProfile("optimizer", 3, 30, 10, 0.05, 0.10, 0.02, "min_max_efficiency"),
        SyntheticProfile("churn_risk", 1, 8, 90, 0.0, 0.0, 0.30, "drift_away"),
        SyntheticProfile("offline_heavy", 1, 10, 120, 0.0, 0.05, 0.80, "offline_returns"),
        SyntheticProfile("adversarial", 5, 60, 1, 0.10, 0.50, 0.40, "abuse_limits"),
    )


@dataclass(frozen=True, slots=True)
class SessionSchedule:
    """When simulated players are active across a simulated day."""

    active_hours: tuple[int, ...] = (9, 12, 15, 18, 20, 21, 22)
    days: int = 7

    def __post_init__(self) -> None:
        if not self.active_hours or any(not 0 <= hour <= 23 for hour in self.active_hours):
            raise SimulationError("schedule_hours_invalid")
        if len(set(self.active_hours)) != len(self.active_hours):
            raise SimulationError("schedule_hours_duplicate")
        if self.days < 1:
            raise SimulationError("schedule_days_invalid")


@dataclass(frozen=True, slots=True)
class NetworkBehavior:
    packet_loss_ratio: float = 0.0
    latency_ms_p95: int = 80
    disconnect_probability_per_session: float = 0.01

    def __post_init__(self) -> None:
        for name in ("packet_loss_ratio", "disconnect_probability_per_session"):
            if not 0.0 <= getattr(self, name) <= 1.0:
                raise SimulationError("network_probability_invalid")
        if self.latency_ms_p95 < 0:
            raise SimulationError("network_latency_invalid")


@dataclass(frozen=True, slots=True)
class PaymentBehavior:
    purchase_probability_multiplier: float = 1.0
    refund_probability: float = 0.0
    chargeback_probability: float = 0.0

    def __post_init__(self) -> None:
        for name in (
            "purchase_probability_multiplier",
            "refund_probability",
            "chargeback_probability",
        ):
            if getattr(self, name) < 0.0:
                raise SimulationError("payment_behavior_invalid")
        if self.refund_probability > 1.0 or self.chargeback_probability > 1.0:
            raise SimulationError("payment_behavior_invalid")


@dataclass(frozen=True, slots=True)
class AdBehavior:
    impression_probability: float = 0.5
    click_probability: float = 0.05

    def __post_init__(self) -> None:
        for name in ("impression_probability", "click_probability"):
            if not 0.0 <= getattr(self, name) <= 1.0:
                raise SimulationError("ad_behavior_invalid")


@dataclass(frozen=True, slots=True)
class SimulationBudget:
    cpu_seconds: int = 3600
    memory_mb: int = 4096
    wall_clock_seconds: int = 7200
    cost_usd_cap: float = 5.0

    def __post_init__(self) -> None:
        for name in ("cpu_seconds", "memory_mb", "wall_clock_seconds"):
            if getattr(self, name) < 1:
                raise SimulationError("budget_invalid")
        if self.cost_usd_cap <= 0.0:
            raise SimulationError("budget_invalid")


def _hex64(value: str, code: str) -> str:
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise SimulationError(code)
    return value


@dataclass(frozen=True, slots=True)
class SimulationSpec:
    """A fully pinned, content-addressed run specification."""

    engine_digest: str
    schema_digest: str
    definition_digest: str
    module_digests: Mapping[str, str]
    save_schema_version: int
    strategy_version: str
    profiles: tuple[SyntheticProfile, ...]
    cohort_size: int
    seeds: tuple[int, ...]
    simulated_hours: int
    schedule: SessionSchedule
    network: NetworkBehavior
    payment: PaymentBehavior
    ad: AdBehavior
    metrics: tuple[str, ...]
    budget: SimulationBudget
    force_recompute: bool = False
    artifacts: tuple[str, ...] = ARTIFACT_KINDS

    def __post_init__(self) -> None:
        _hex64(self.engine_digest, "engine_digest_invalid")
        _hex64(self.schema_digest, "schema_digest_invalid")
        _hex64(self.definition_digest, "definition_digest_invalid")
        for name, digest in self.module_digests.items():
            if not name or _hex64(digest, "module_digest_invalid") != digest:
                raise SimulationError("module_digest_invalid")
        if self.save_schema_version < 1:
            raise SimulationError("save_schema_invalid")
        if not self.strategy_version:
            raise SimulationError("strategy_version_required")
        if not self.profiles:
            raise SimulationError("profiles_required")
        if self.cohort_size < 1:
            raise SimulationError("cohort_invalid")
        if not self.seeds:
            raise SimulationError("seeds_required")
        if len(set(self.seeds)) != len(self.seeds):
            raise SimulationError("seeds_duplicate")
        if any(seed < 0 or seed >= (1 << 128) for seed in self.seeds):
            raise SimulationError("seed_range_invalid")
        if self.simulated_hours < 1:
            raise SimulationError("duration_invalid")
        if not self.metrics:
            raise SimulationError("metrics_required")
        if any(metric not in REQUIRED_METRICS for metric in self.metrics):
            raise SimulationError("metric_not_registered")
        if len(set(self.metrics)) != len(self.metrics):
            raise SimulationError("metrics_duplicate")
        if any(artifact not in ARTIFACT_KINDS for artifact in self.artifacts):
            raise SimulationError("artifact_kind_invalid")

    def canonical_payload(self) -> bytes:
        profiles = [
            {
                **profile.as_dict(),
                "spend_probability": _decimal_text(profile.spend_probability),
                "rewarded_ad_probability": _decimal_text(profile.rewarded_ad_probability),
                "offline_probability": _decimal_text(profile.offline_probability),
            }
            for profile in self.profiles
        ]
        return canonical_bytes(
            {
                "engine_digest": self.engine_digest,
                "schema_digest": self.schema_digest,
                "definition_digest": self.definition_digest,
                "module_digests": dict(sorted(self.module_digests.items())),
                "save_schema_version": self.save_schema_version,
                "strategy_version": self.strategy_version,
                "profiles": profiles,
                "cohort_size": self.cohort_size,
                "seeds": list(self.seeds),
                "simulated_hours": self.simulated_hours,
                "schedule": {
                    "active_hours": list(self.schedule.active_hours),
                    "days": self.schedule.days,
                },
                "network": {
                    "packet_loss_ratio": _decimal_text(self.network.packet_loss_ratio),
                    "latency_ms_p95": self.network.latency_ms_p95,
                    "disconnect_probability_per_session": _decimal_text(
                        self.network.disconnect_probability_per_session
                    ),
                },
                "payment": {
                    "purchase_probability_multiplier": _decimal_text(
                        self.payment.purchase_probability_multiplier
                    ),
                    "refund_probability": _decimal_text(self.payment.refund_probability),
                    "chargeback_probability": _decimal_text(self.payment.chargeback_probability),
                },
                "ad": {
                    "impression_probability": _decimal_text(self.ad.impression_probability),
                    "click_probability": _decimal_text(self.ad.click_probability),
                },
                "metrics": list(self.metrics),
                "budget": {
                    "cpu_seconds": self.budget.cpu_seconds,
                    "memory_mb": self.budget.memory_mb,
                    "wall_clock_seconds": self.budget.wall_clock_seconds,
                    "cost_usd_cap": _decimal_text(self.budget.cost_usd_cap),
                },
                "artifacts": list(self.artifacts),
            }
        )

    @property
    def digest(self) -> str:
        """The content address: repeated specifications share it."""
        return hashlib.sha256(self.canonical_payload()).hexdigest()

    @property
    def cache_key(self) -> str:
        """The stored-result address; force recompute never changes it."""
        return self.digest

    def player_seeds(self, seed_index: int = 0) -> tuple[int, ...]:
        """Deterministic 128-bit seeds per (profile, cohort member, seed).

        The runtime PCG64 consumes 128-bit seeds; derivation is a stable
        SHA-256 over the specification digest and the slot coordinates,
        so identical specifications and seed indices generate identical
        streams while every slot stays distinct.
        """
        if seed_index < 0 or seed_index >= len(self.seeds):
            raise SimulationError("seed_index_invalid")
        seed = self.seeds[seed_index]
        derived: list[int] = []
        for profile_index in range(len(self.profiles)):
            for member in range(self.cohort_size):
                material = f"{self.digest}:{profile_index}:{member}:{seed_index}:{seed}".encode()
                derived.append(int.from_bytes(hashlib.sha256(material).digest()[:16], "big"))
        return tuple(derived)

    def artifact_keys(self, studio_id: str, game_id: str) -> dict[str, str]:
        """R2 keys use `<studio>/<game>/<artifact_type>/<digest>`."""
        keys: dict[str, str] = {}
        for artifact in self.artifacts:
            keys[artifact] = f"{studio_id}/{game_id}/{artifact}/{self.digest}"
        return keys


@dataclass(frozen=True, slots=True)
class StoredResult:
    """The cached outcome bound to a specification digest and tenant scope."""

    spec_digest: str
    result_digest: str
    object_keys: Mapping[str, str] = field(default_factory=dict)
    studio_id: str = ""
    game_id: str = ""

    def __post_init__(self) -> None:
        _hex64(self.spec_digest, "spec_digest_invalid")
        _hex64(self.result_digest, "result_digest_invalid")
        if bool(self.studio_id) != bool(self.game_id):
            raise SimulationError("result_cache_scope_invalid")


class ResultCache:
    """Content-addressed results scoped per studio/game: repeated specs reuse output."""

    def __init__(self) -> None:
        import threading

        self._lock = threading.RLock()
        self._entries: dict[tuple[str, str, str], StoredResult] = {}

    def store(self, result: StoredResult) -> None:
        key = (result.spec_digest, result.studio_id, result.game_id)
        with self._lock:
            existing = self._entries.get(key)
            if existing is not None and existing != result:
                raise SimulationError("result_cache_conflict")
            self._entries[key] = result

    def lookup(
        self, spec: SimulationSpec, *, studio_id: str = "", game_id: str = ""
    ) -> StoredResult | None:
        """Force-recompute specs are excluded from cache hits by contract."""
        if spec.force_recompute:
            return None
        with self._lock:
            return self._entries.get((spec.digest, studio_id, game_id))

    def entries(self) -> tuple[StoredResult, ...]:
        with self._lock:
            return tuple(self._entries.values())
