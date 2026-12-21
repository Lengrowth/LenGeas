"""Seeded balance/exploit defect corpus with assertions and signed reports."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol

from packages.domain.balance_assertions import (
    AssertionReport,
    BalanceTarget,
    evaluate_assertions,
)
from packages.domain.simulation_spec import (
    PROFILE_KINDS,
    REQUIRED_METRICS,
    AdBehavior,
    NetworkBehavior,
    PaymentBehavior,
    SessionSchedule,
    SimulationBudget,
    SimulationSpec,
    default_profile_catalog,
)
from packages.runtime.src.lengeas_runtime.serialization import canonical_bytes
from packages.simulation.metrics import ModelBehavior
from packages.simulation.runner import SimulationResult, SimulationRunner

REQUIRED_DEFECTS = (
    "progression-fast",
    "progression-slow",
    "profitable-loop",
    "impossible-node",
    "excessive-ad",
    "weak-sink",
    "overflow",
    "purchase-duplication",
)
ADDITIONAL_SCENARIOS = ("exchange-cycle", "claim-loop", "offline-abuse")


class CorpusError(ValueError):
    """The corpus report violated coverage, assertion, or signing requirements."""


class CorpusSigner(Protocol):
    @property
    def public_key_hex(self) -> str: ...

    def sign(self, payload: bytes) -> str: ...


class Ed25519CorpusSigner:
    """Ed25519 signer for corpus reports; private key material is never stored."""

    def __init__(self, private_key: Any) -> None:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        if not isinstance(private_key, Ed25519PrivateKey):
            raise CorpusError("corpus_signer_key_invalid")
        self._private_key = private_key
        self._public_key_hex = (
            private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        )

    @classmethod
    def generate(cls) -> Ed25519CorpusSigner:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def from_private_bytes(cls, payload: bytes) -> Ed25519CorpusSigner:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        try:
            return cls(Ed25519PrivateKey.from_private_bytes(payload))
        except ValueError as error:
            raise CorpusError("corpus_signer_key_invalid") from error

    @property
    def public_key_hex(self) -> str:
        return self._public_key_hex

    def sign(self, payload: bytes) -> str:
        return self._private_key.sign(payload).hex()


def default_corpus_spec() -> SimulationSpec:
    """The pinned corpus specification: all eleven profiles and required metrics."""
    return SimulationSpec(
        engine_digest="1" * 64,
        schema_digest="2" * 64,
        definition_digest="3" * 64,
        module_digests={"idle": "4" * 64},
        save_schema_version=1,
        strategy_version="2026-12",
        profiles=default_profile_catalog(),
        cohort_size=1,
        seeds=(0x9E3779B97F4A7C15,),
        simulated_hours=24,
        schedule=SessionSchedule(active_hours=(0,), days=1),
        network=NetworkBehavior(),
        payment=PaymentBehavior(),
        ad=AdBehavior(),
        metrics=REQUIRED_METRICS,
        budget=SimulationBudget(),
    )


def _baseline_assertions() -> tuple[BalanceTarget, ...]:
    return (
        BalanceTarget(
            "baseline_progression_upgrade",
            "milestone_completion_rate",
            dimension="first_upgrade",
            min_value=Decimal("0.5"),
            description="At least half of synthetic players reach the first upgrade.",
        ),
        BalanceTarget(
            "baseline_progression_content",
            "milestone_completion_rate",
            dimension="first_content_node",
            min_value=Decimal("0.2"),
            description="A meaningful share reaches the first content node.",
        ),
        BalanceTarget(
            "baseline_faucet_floor",
            "resource_faucet",
            min_value=Decimal(300),
            max_value=Decimal(100_000),
            description="Faucet stays inside the designed economy band.",
        ),
        BalanceTarget(
            "baseline_inflation_ceiling",
            "inflation",
            max_value=Decimal(10),
            description="Faucet/sink ratio remains bounded.",
        ),
        BalanceTarget(
            "baseline_overflow_free",
            "overflow",
            max_value=Decimal(0),
            description="No overflow events in the healthy baseline.",
        ),
        BalanceTarget(
            "baseline_ad_ceiling",
            "ad_opportunities",
            max_value=Decimal(50),
            description="Ad opportunities stay below the excessive-ad threshold.",
        ),
        BalanceTarget(
            "baseline_purchase_price",
            "purchase_value_distribution",
            percentile="max",
            max_value=Decimal(499),
            description="Purchase value never exceeds the catalog price.",
        ),
        BalanceTarget(
            "baseline_paywall_detection",
            "paywall_detection",
            min_value=Decimal("0.5"),
            description="The corpus exercises paywall detection.",
        ),
        BalanceTarget(
            "baseline_state_growth",
            "state_size_growth",
            min_value=Decimal(1),
            max_value=Decimal(100_000),
            description="Persisted state growth stays bounded.",
        ),
        BalanceTarget(
            "baseline_sessions",
            "session_count",
            min_value=Decimal(1),
            description="Every synthetic cohort runs sessions.",
        ),
    )


@dataclass(frozen=True, slots=True)
class ScenarioDefinition:
    scenario_id: str
    category: str
    description: str
    behavior: ModelBehavior
    assertions: tuple[BalanceTarget, ...]


def _scenario_definitions() -> tuple[ScenarioDefinition, ...]:
    return (
        ScenarioDefinition(
            "progression-fast",
            "defect",
            "Seeded fast progression floods faucets beyond the economy band.",
            ModelBehavior(progression_speed=1000),
            (
                BalanceTarget(
                    "defect_progression_fast_faucet",
                    "resource_faucet",
                    max_value=Decimal(100_000),
                ),
            ),
        ),
        ScenarioDefinition(
            "progression-slow",
            "defect",
            "Seeded slow progression starves the faucet floor.",
            ModelBehavior(progression_divisor=1_000_000),
            (
                BalanceTarget(
                    "defect_progression_slow_faucet",
                    "resource_faucet",
                    min_value=Decimal(300),
                ),
            ),
        ),
        ScenarioDefinition(
            "profitable-loop",
            "defect",
            "Seeded profitable loop creates unbounded inflation.",
            ModelBehavior(profitable_loop=True),
            (
                BalanceTarget(
                    "defect_profitable_loop_inflation",
                    "inflation",
                    max_value=Decimal(10),
                ),
            ),
        ),
        ScenarioDefinition(
            "impossible-node",
            "defect",
            "Seeded impossible content node blocks progression completion.",
            ModelBehavior(impossible_node=True),
            (
                BalanceTarget(
                    "defect_impossible_node_completion",
                    "milestone_completion_rate",
                    dimension="first_content_node",
                    min_value=Decimal("0.2"),
                ),
            ),
        ),
        ScenarioDefinition(
            "excessive-ad",
            "defect",
            "Seeded excessive ad pressure exceeds the opportunity ceiling.",
            ModelBehavior(ad_pressure=20),
            (
                BalanceTarget(
                    "defect_excessive_ad_opportunities",
                    "ad_opportunities",
                    max_value=Decimal(50),
                ),
            ),
        ),
        ScenarioDefinition(
            "weak-sink",
            "defect",
            "Seeded weak sinks let inflation escape the baseline ceiling.",
            ModelBehavior(weak_sink=True),
            (
                BalanceTarget(
                    "defect_weak_sink_inflation",
                    "inflation",
                    max_value=Decimal(5),
                ),
            ),
        ),
        ScenarioDefinition(
            "overflow",
            "defect",
            "Seeded overflow events exceed the zero-overflow invariant.",
            ModelBehavior(overflow=True),
            (
                BalanceTarget(
                    "defect_overflow_zero",
                    "overflow",
                    max_value=Decimal(0),
                ),
            ),
        ),
        ScenarioDefinition(
            "purchase-duplication",
            "defect",
            "Seeded purchase duplication doubles granted purchase value.",
            ModelBehavior(purchase_duplication=True),
            (
                BalanceTarget(
                    "defect_purchase_duplication_price",
                    "purchase_value_distribution",
                    percentile="max",
                    max_value=Decimal(499),
                ),
            ),
        ),
        ScenarioDefinition(
            "exchange-cycle",
            "exploit",
            "Seeded exchange cycle produces net-positive resource circulation.",
            ModelBehavior(exchange_cycle=True),
            (
                BalanceTarget(
                    "exploit_exchange_cycle_inflation",
                    "inflation",
                    max_value=Decimal(10),
                ),
            ),
        ),
        ScenarioDefinition(
            "claim-loop",
            "exploit",
            "Seeded claim loop inflates the faucet beyond the baseline band.",
            ModelBehavior(claim_loop=True),
            (
                BalanceTarget(
                    "exploit_claim_loop_faucet",
                    "resource_faucet",
                    max_value=Decimal(620),
                ),
            ),
        ),
        ScenarioDefinition(
            "offline-abuse",
            "exploit",
            "Seeded offline abuse credits excess faucet value on return.",
            ModelBehavior(offline_abuse=True),
            (
                BalanceTarget(
                    "exploit_offline_abuse_faucet",
                    "resource_faucet",
                    max_value=Decimal(1000),
                ),
            ),
        ),
    )


def _metric_snapshot(aggregate: Mapping[str, Any]) -> dict[str, Any]:
    overall = aggregate.get("overall")
    if not isinstance(overall, Mapping):
        return {}
    snapshot: dict[str, Any] = {}
    for metric in (
        "resource_faucet",
        "resource_sink",
        "inflation",
        "ad_opportunities",
        "overflow",
        "purchase_value_distribution",
        "state_size_growth",
        "paywall_detection",
        "session_count",
    ):
        value = overall.get(metric)
        if isinstance(value, Mapping):
            snapshot[metric] = {
                key: value[key] for key in ("mean", "p50", "max", "count") if key in value
            }
    milestone = overall.get("milestone_completion_rate")
    if isinstance(milestone, Mapping):
        snapshot["milestone_completion_rate"] = {
            str(name): dict(value) if isinstance(value, Mapping) else value
            for name, value in sorted(milestone.items())
        }
    return snapshot


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    scenario_id: str
    category: str
    description: str
    behavior_digest: str
    spec_digest: str
    result_digest: str
    assertions_digest: str
    caught: bool
    publication_blocked: bool
    failing_assertions: tuple[str, ...]
    assertion_counts: Mapping[str, int]
    sample_count: int
    metrics: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "category": self.category,
            "description": self.description,
            "behavior_digest": self.behavior_digest,
            "spec_digest": self.spec_digest,
            "result_digest": self.result_digest,
            "assertions_digest": self.assertions_digest,
            "caught": self.caught,
            "publication_blocked": self.publication_blocked,
            "failing_assertions": list(self.failing_assertions),
            "assertion_counts": dict(self.assertion_counts),
            "sample_count": self.sample_count,
            "metrics": dict(self.metrics),
        }


@dataclass(frozen=True, slots=True)
class CorpusReport:
    report_version: str
    generated_at: str
    spec_digest: str
    baseline_result_digest: str
    profiles: tuple[str, ...]
    required_profiles_covered: bool
    required_metrics_covered: bool
    required_defects: tuple[str, ...]
    defects_caught: bool
    baseline_ok: bool
    baseline_assertions_digest: str
    progression_targets: Mapping[str, Any]
    scenarios: tuple[ScenarioResult, ...]
    report_digest: str
    signature_algorithm: str = ""
    public_key: str = ""
    signature: str = ""

    def payload(self) -> dict[str, Any]:
        return {
            "report_version": self.report_version,
            "generated_at": self.generated_at,
            "spec_digest": self.spec_digest,
            "baseline_result_digest": self.baseline_result_digest,
            "profiles": list(self.profiles),
            "required_profiles_covered": self.required_profiles_covered,
            "required_metrics_covered": self.required_metrics_covered,
            "required_defects": list(self.required_defects),
            "defects_caught": self.defects_caught,
            "baseline_ok": self.baseline_ok,
            "baseline_assertions_digest": self.baseline_assertions_digest,
            "progression_targets": dict(self.progression_targets),
            "scenarios": [scenario.as_dict() for scenario in self.scenarios],
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.payload(),
            "report_digest": self.report_digest,
            "signed": self.signed,
            "signature_algorithm": self.signature_algorithm,
            "public_key": self.public_key,
            "signature": self.signature,
        }

    @property
    def signed(self) -> bool:
        return bool(self.signature and self.public_key and self.signature_algorithm)

    def verify(self) -> bool:
        payload = self.payload()
        digest = hashlib.sha256(canonical_bytes(payload)).hexdigest()
        if digest != self.report_digest:
            return False
        if not self.signed:
            return True
        if self.signature_algorithm != "ed25519":
            return False
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        try:
            public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(self.public_key))
            public_key.verify(bytes.fromhex(self.signature), canonical_bytes(payload))
        except (ValueError, InvalidSignature):
            return False
        return True


def _run_scenario(
    runner: SimulationRunner,
    spec: SimulationSpec,
    definition: ScenarioDefinition,
    studio_id: str,
    game_id: str,
) -> tuple[SimulationResult, AssertionReport]:
    result = runner.run(
        spec,
        studio_id=studio_id,
        game_id=game_id,
        behavior=definition.behavior,
        assertions=[target.as_dict() for target in definition.assertions],
    )
    report = evaluate_assertions(definition.assertions, result.aggregate)
    return result, report


def build_corpus_report(
    *,
    spec: SimulationSpec | None = None,
    studio_id: str = "studio-corpus",
    game_id: str = "game-corpus",
    signer: CorpusSigner | None = None,
    clock: Callable[[], datetime] | None = None,
) -> CorpusReport:
    """Run the baseline and seeded scenarios and build a verifiable report."""
    pinned = spec or default_corpus_spec()
    if tuple(profile.kind for profile in pinned.profiles) != PROFILE_KINDS:
        raise CorpusError("corpus_profiles_incomplete")
    missing_metrics = sorted(set(REQUIRED_METRICS) - set(pinned.metrics))
    if missing_metrics:
        raise CorpusError("corpus_metrics_incomplete")
    generated = clock() if clock is not None else datetime(2026, 1, 1, tzinfo=UTC)
    if generated.tzinfo is None or generated.utcoffset() is None:
        raise CorpusError("corpus_clock_invalid")
    generated_text = generated.astimezone(UTC).isoformat().replace("+00:00", "Z")
    baseline_runner = SimulationRunner()
    baseline = baseline_runner.run(
        pinned,
        studio_id=studio_id,
        game_id=game_id,
        behavior=ModelBehavior(),
        assertions=[target.as_dict() for target in _baseline_assertions()],
    )
    baseline_report = evaluate_assertions(_baseline_assertions(), baseline.aggregate)
    cohorts = baseline.aggregate.get("cohorts", {})
    profiles = tuple(sorted(cohorts)) if isinstance(cohorts, Mapping) else ()
    required_profiles_covered = set(profiles) == set(PROFILE_KINDS)
    overall = baseline.aggregate.get("overall", {})
    progression_targets: dict[str, Any] = {}
    if isinstance(overall, Mapping):
        for key in (
            "milestone_completion_rate",
            "milestone_percentiles",
            "time_to_first_action",
            "time_to_first_upgrade",
            "state_size_growth",
            "paywall_detection",
        ):
            value = overall.get(key)
            if isinstance(value, Mapping):
                progression_targets[key] = {
                    str(name): (dict(item) if isinstance(item, Mapping) else item)
                    for name, item in sorted(value.items())
                }
            elif value is not None:
                progression_targets[key] = value
    scenario_results: list[ScenarioResult] = []
    for definition in _scenario_definitions():
        result, assertion_report = _run_scenario(
            SimulationRunner(), pinned, definition, studio_id, game_id
        )
        caught = assertion_report.publication_blocked and any(
            item.status == "fail" for item in assertion_report.results
        )
        scenario_results.append(
            ScenarioResult(
                definition.scenario_id,
                definition.category,
                definition.description,
                definition.behavior.digest,
                result.spec_digest,
                result.result_digest,
                assertion_report.digest,
                caught,
                assertion_report.publication_blocked,
                assertion_report.blocking_failures,
                assertion_report.counts,
                result.completed_samples,
                _metric_snapshot(result.aggregate),
            )
        )
    by_id = {scenario.scenario_id: scenario for scenario in scenario_results}
    defects_caught = all(
        defect_id in by_id and by_id[defect_id].caught for defect_id in REQUIRED_DEFECTS
    )
    payload: dict[str, Any] = {
        "report_version": "1.0.0",
        "generated_at": generated_text,
        "spec_digest": pinned.digest,
        "baseline_result_digest": baseline.result_digest,
        "profiles": list(profiles),
        "required_profiles_covered": required_profiles_covered,
        "required_metrics_covered": not missing_metrics,
        "required_defects": list(REQUIRED_DEFECTS),
        "defects_caught": defects_caught,
        "baseline_ok": not baseline_report.publication_blocked,
        "baseline_assertions_digest": baseline_report.digest,
        "progression_targets": progression_targets,
        "scenarios": [scenario.as_dict() for scenario in scenario_results],
    }
    digest = hashlib.sha256(canonical_bytes(payload)).hexdigest()
    signature = ""
    public_key = ""
    algorithm = ""
    if signer is not None:
        signature = signer.sign(canonical_bytes(payload))
        public_key = signer.public_key_hex
        algorithm = "ed25519"
    return CorpusReport(
        "1.0.0",
        generated_text,
        pinned.digest,
        baseline.result_digest,
        profiles,
        required_profiles_covered,
        not missing_metrics,
        REQUIRED_DEFECTS,
        defects_caught,
        not baseline_report.publication_blocked,
        baseline_report.digest,
        progression_targets,
        tuple(scenario_results),
        digest,
        algorithm,
        public_key,
        signature,
    )


def verify_corpus_report(report: Mapping[str, Any]) -> bool:
    """Verify a serialized corpus report's digest and optional Ed25519 signature."""
    try:
        scenarios = tuple(
            ScenarioResult(
                str(item["scenario_id"]),
                str(item["category"]),
                str(item["description"]),
                str(item["behavior_digest"]),
                str(item["spec_digest"]),
                str(item["result_digest"]),
                str(item["assertions_digest"]),
                bool(item["caught"]),
                bool(item["publication_blocked"]),
                tuple(str(value) for value in item["failing_assertions"]),
                dict(item["assertion_counts"]),
                int(item["sample_count"]),
                dict(item["metrics"]),
            )
            for item in report["scenarios"]
        )
        parsed = CorpusReport(
            str(report["report_version"]),
            str(report["generated_at"]),
            str(report["spec_digest"]),
            str(report["baseline_result_digest"]),
            tuple(str(value) for value in report["profiles"]),
            bool(report["required_profiles_covered"]),
            bool(report["required_metrics_covered"]),
            tuple(str(value) for value in report["required_defects"]),
            bool(report["defects_caught"]),
            bool(report["baseline_ok"]),
            str(report["baseline_assertions_digest"]),
            dict(report["progression_targets"]),
            scenarios,
            str(report["report_digest"]),
            str(report.get("signature_algorithm", "")),
            str(report.get("public_key", "")),
            str(report.get("signature", "")),
        )
    except (KeyError, TypeError, ValueError):
        return False
    return parsed.verify()


def corpus_summary(report: CorpusReport) -> dict[str, Any]:
    """Compact summary for evidence manifests and dashboards."""
    return {
        "report_digest": report.report_digest,
        "signed": report.signed,
        "public_key": report.public_key,
        "baseline_ok": report.baseline_ok,
        "required_profiles_covered": report.required_profiles_covered,
        "required_metrics_covered": report.required_metrics_covered,
        "defects_caught": report.defects_caught,
        "defect_ids": [
            scenario.scenario_id for scenario in report.scenarios if scenario.category == "defect"
        ],
        "exploit_ids": [
            scenario.scenario_id for scenario in report.scenarios if scenario.category == "exploit"
        ],
    }


def scenario_ids(report: CorpusReport) -> Sequence[str]:
    return tuple(scenario.scenario_id for scenario in report.scenarios)
