"""Release gate: simulation, balance, experiments, monetization, data quality, cost."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any

from packages.domain.balance_assertions import AssertionReport
from packages.domain.simulation_spec import (
    ARTIFACT_KINDS,
    PROFILE_KINDS,
    REQUIRED_METRICS,
)
from packages.runtime.src.lengeas_runtime.serialization import canonical_bytes

_PRECISION = Decimal("0.000001")


class ReleaseGateError(ValueError):
    """Release evidence or gate configuration violated its contract."""


def _decimal(value: Any, code: str) -> Decimal:
    try:
        if isinstance(value, bool):
            raise ReleaseGateError(code)
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ReleaseGateError(code) from error
    if not parsed.is_finite():
        raise ReleaseGateError(code)
    return parsed


def _text(value: Decimal) -> str:
    if value == 0:
        return "0"
    rounded = value.quantize(_PRECISION, rounding=ROUND_HALF_EVEN).normalize()
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"-0", ""} else text


def _hex64(value: str, code: str) -> str:
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise ReleaseGateError(code)
    return value


@dataclass(frozen=True, slots=True)
class GateFinding:
    code: str
    category: str
    detail: str
    refs: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "category": self.category,
            "detail": self.detail,
            "refs": list(self.refs),
        }


@dataclass(frozen=True, slots=True)
class SimulationEvidence:
    spec_digest: str
    result_digest: str
    repeated_digests_match: bool
    artifact_digests: Mapping[str, str]
    profiles: tuple[str, ...]
    metrics: tuple[str, ...]
    cost_usd: Decimal | str | int
    cost_budget_usd: Decimal | str | int

    def __post_init__(self) -> None:
        _hex64(self.spec_digest, "simulation_spec_digest_invalid")
        _hex64(self.result_digest, "simulation_result_digest_invalid")
        artifacts = dict(self.artifact_digests)
        for kind, digest in artifacts.items():
            if kind not in ARTIFACT_KINDS:
                raise ReleaseGateError("simulation_artifact_kind_invalid")
            _hex64(digest, "simulation_artifact_digest_invalid")
        object.__setattr__(self, "artifact_digests", artifacts)
        object.__setattr__(self, "profiles", tuple(self.profiles))
        object.__setattr__(self, "metrics", tuple(self.metrics))
        cost = _decimal(self.cost_usd, "simulation_cost_invalid")
        budget = _decimal(self.cost_budget_usd, "simulation_cost_budget_invalid")
        if cost < 0 or budget <= 0:
            raise ReleaseGateError("simulation_cost_invalid")
        object.__setattr__(self, "cost_usd", cost)
        object.__setattr__(self, "cost_budget_usd", budget)

    def as_dict(self) -> dict[str, Any]:
        return {
            "spec_digest": self.spec_digest,
            "result_digest": self.result_digest,
            "repeated_digests_match": self.repeated_digests_match,
            "artifact_digests": dict(sorted(self.artifact_digests.items())),
            "profiles": list(self.profiles),
            "metrics": list(self.metrics),
            "cost_usd": _text(_decimal(self.cost_usd, "simulation_cost_invalid")),
            "cost_budget_usd": _text(
                _decimal(self.cost_budget_usd, "simulation_cost_budget_invalid")
            ),
        }


@dataclass(frozen=True, slots=True)
class ExperimentCompatibilityReport:
    experiment_ids: tuple[str, ...] = ()
    incompatible: tuple[str, ...] = ()
    invalid_results: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    checked: int = 0

    @property
    def ok(self) -> bool:
        return not self.blockers and not self.incompatible and not self.invalid_results

    def as_dict(self) -> dict[str, Any]:
        return {
            "experiment_ids": list(self.experiment_ids),
            "incompatible": list(self.incompatible),
            "invalid_results": list(self.invalid_results),
            "blockers": list(self.blockers),
            "checked": self.checked,
            "ok": self.ok,
        }


@dataclass(frozen=True, slots=True)
class MonetizationSafetyReport:
    ads_policy_passed: bool
    offers_policy_passed: bool
    kill_switches_ready: bool
    purchase_reconciliation_ok: bool
    blockers: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return (
            self.ads_policy_passed
            and self.offers_policy_passed
            and self.kill_switches_ready
            and self.purchase_reconciliation_ok
            and not self.blockers
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "ads_policy_passed": self.ads_policy_passed,
            "offers_policy_passed": self.offers_policy_passed,
            "kill_switches_ready": self.kill_switches_ready,
            "purchase_reconciliation_ok": self.purchase_reconciliation_ok,
            "blockers": list(self.blockers),
            "ok": self.ok,
        }


@dataclass(frozen=True, slots=True)
class DataQualityEvidence:
    valid: bool
    invalid_markers: tuple[str, ...] = ()
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.valid and not self.invalid_markers

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "invalid_markers": list(self.invalid_markers),
            "reason": self.reason,
            "ok": self.ok,
        }


@dataclass(frozen=True, slots=True)
class ReleaseEvidence:
    studio_id: str
    game_id: str
    simulation: SimulationEvidence
    balance_report: AssertionReport | None
    experiment_compatibility: ExperimentCompatibilityReport | None
    monetization_safety: MonetizationSafetyReport | None
    data_quality: DataQualityEvidence | None
    definition_digest: str | None = None

    def __post_init__(self) -> None:
        if not self.studio_id or not self.game_id:
            raise ReleaseGateError("release_evidence_scope_required")
        if self.definition_digest is not None:
            _hex64(self.definition_digest, "release_definition_digest_invalid")

    def as_dict(self) -> dict[str, Any]:
        return {
            "studio_id": self.studio_id,
            "game_id": self.game_id,
            "definition_digest": self.definition_digest,
            "simulation": self.simulation.as_dict(),
            "balance_report": (
                self.balance_report.as_dict() if self.balance_report is not None else None
            ),
            "experiment_compatibility": (
                self.experiment_compatibility.as_dict()
                if self.experiment_compatibility is not None
                else None
            ),
            "monetization_safety": (
                self.monetization_safety.as_dict() if self.monetization_safety is not None else None
            ),
            "data_quality": (
                self.data_quality.as_dict() if self.data_quality is not None else None
            ),
        }

    @property
    def digest(self) -> str:
        return hashlib.sha256(canonical_bytes(self.as_dict())).hexdigest()


@dataclass(frozen=True, slots=True)
class ReleaseReport:
    studio_id: str
    game_id: str
    passed: bool
    blockers: tuple[GateFinding, ...]
    warnings: tuple[GateFinding, ...]
    evidence_digest: str
    report_digest: str
    generated_at: str

    def payload(self) -> dict[str, Any]:
        return {
            "studio_id": self.studio_id,
            "game_id": self.game_id,
            "passed": self.passed,
            "blockers": [finding.as_dict() for finding in self.blockers],
            "warnings": [finding.as_dict() for finding in self.warnings],
            "evidence_digest": self.evidence_digest,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.payload(),
            "report_digest": self.report_digest,
            "generated_at": self.generated_at,
        }


class ReleaseGateService:
    """Fail-closed release gate over simulation, balance, experiments, and money."""

    def __init__(
        self,
        *,
        required_profiles: Sequence[str] = PROFILE_KINDS,
        required_metrics: Sequence[str] = REQUIRED_METRICS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._required_profiles = tuple(required_profiles)
        self._required_metrics = tuple(required_metrics)
        self._clock = clock or (lambda: datetime.now(UTC))

    def evaluate(self, evidence: ReleaseEvidence) -> ReleaseReport:
        blockers: list[GateFinding] = []
        warnings: list[GateFinding] = []
        simulation = evidence.simulation
        if not simulation.repeated_digests_match:
            blockers.append(
                GateFinding(
                    "simulation_digests_mismatch",
                    "simulation",
                    "Repeated simulations did not match their result digests.",
                )
            )
        missing_artifacts = sorted(set(ARTIFACT_KINDS) - set(simulation.artifact_digests))
        if missing_artifacts:
            blockers.append(
                GateFinding(
                    "simulation_artifacts_incomplete",
                    "simulation",
                    "Required simulation artifacts are missing.",
                    tuple(missing_artifacts),
                )
            )
        missing_profiles = sorted(set(self._required_profiles) - set(simulation.profiles))
        if missing_profiles:
            blockers.append(
                GateFinding(
                    "simulation_profiles_incomplete",
                    "simulation",
                    "Required synthetic player profiles are missing.",
                    tuple(missing_profiles),
                )
            )
        missing_metrics = sorted(set(self._required_metrics) - set(simulation.metrics))
        if missing_metrics:
            blockers.append(
                GateFinding(
                    "simulation_metrics_incomplete",
                    "simulation",
                    "Required simulation metrics are missing.",
                    tuple(missing_metrics),
                )
            )
        cost = _decimal(simulation.cost_usd, "simulation_cost_invalid")
        budget = _decimal(simulation.cost_budget_usd, "simulation_cost_budget_invalid")
        if cost > budget:
            blockers.append(
                GateFinding(
                    "cost_budget_exceeded",
                    "cost",
                    f"Simulation cost {_text(cost)} exceeds budget {_text(budget)}.",
                )
            )
        balance = evidence.balance_report
        if balance is None:
            blockers.append(
                GateFinding(
                    "balance_evidence_missing",
                    "balance",
                    "Balance assertion evidence is required for publication.",
                )
            )
        elif not balance.results:
            blockers.append(
                GateFinding(
                    "balance_evidence_empty",
                    "balance",
                    "Balance assertion evidence has no results.",
                )
            )
        else:
            for result in balance.results:
                if result.publication_blocking:
                    blockers.append(
                        GateFinding(
                            "balance_warning_unapproved"
                            if result.status == "warn"
                            else "balance_assertion_blocked",
                            "balance",
                            f"{result.assertion_id}: {result.code} ({result.message})",
                            (result.assertion_id,),
                        )
                    )
                elif result.status == "warn":
                    warnings.append(
                        GateFinding(
                            "balance_warning_approved",
                            "balance",
                            f"{result.assertion_id} approved: {result.approval_comment}",
                            (result.assertion_id,),
                        )
                    )
        experiments = evidence.experiment_compatibility
        if experiments is None:
            blockers.append(
                GateFinding(
                    "experiment_compatibility_missing",
                    "experiments",
                    "Experiment compatibility evidence is required for publication.",
                )
            )
        else:
            for blocker in experiments.blockers:
                blockers.append(
                    GateFinding(
                        "experiment_incompatible",
                        "experiments",
                        blocker,
                    )
                )
            for experiment_id in experiments.incompatible:
                blockers.append(
                    GateFinding(
                        "experiment_incompatible",
                        "experiments",
                        "Experiment variant uses undeclared or incompatible fields.",
                        (experiment_id,),
                    )
                )
            for experiment_id in experiments.invalid_results:
                blockers.append(
                    GateFinding(
                        "experiment_results_invalid",
                        "experiments",
                        "Experiment results are invalid (SRM, late exposure, or data quality).",
                        (experiment_id,),
                    )
                )
        monetization = evidence.monetization_safety
        if monetization is None:
            blockers.append(
                GateFinding(
                    "monetization_safety_missing",
                    "monetization",
                    "Monetization safety evidence is required for publication.",
                )
            )
        else:
            if not monetization.ads_policy_passed:
                blockers.append(
                    GateFinding(
                        "monetization_ads_policy_failed",
                        "monetization",
                        "Ad policy checks failed.",
                    )
                )
            if not monetization.offers_policy_passed:
                blockers.append(
                    GateFinding(
                        "monetization_offers_policy_failed",
                        "monetization",
                        "Offer policy checks failed.",
                    )
                )
            if not monetization.kill_switches_ready:
                blockers.append(
                    GateFinding(
                        "monetization_kill_switch_unavailable",
                        "monetization",
                        "Kill switches are not ready for all ad placements and offers.",
                    )
                )
            if not monetization.purchase_reconciliation_ok:
                blockers.append(
                    GateFinding(
                        "monetization_purchase_reconciliation_failed",
                        "monetization",
                        "Purchase lifecycle does not reconcile with entitlements and ledger.",
                    )
                )
            for blocker in monetization.blockers:
                blockers.append(GateFinding("monetization_blocked", "monetization", blocker))
        quality = evidence.data_quality
        if quality is None:
            blockers.append(
                GateFinding(
                    "data_quality_missing",
                    "data_quality",
                    "Data-quality evidence is required for publication.",
                )
            )
        elif not quality.valid or quality.invalid_markers:
            blockers.append(
                GateFinding(
                    "data_quality_invalid",
                    "data_quality",
                    quality.reason or "Data-quality checks marked results invalid.",
                    quality.invalid_markers,
                )
            )
        generated = self._clock()
        if generated.tzinfo is None or generated.utcoffset() is None:
            raise ReleaseGateError("release_gate_clock_invalid")
        payload = {
            "studio_id": evidence.studio_id,
            "game_id": evidence.game_id,
            "passed": not blockers,
            "blockers": [finding.as_dict() for finding in blockers],
            "warnings": [finding.as_dict() for finding in warnings],
            "evidence_digest": evidence.digest,
        }
        report_digest = hashlib.sha256(canonical_bytes(payload)).hexdigest()
        return ReleaseReport(
            evidence.studio_id,
            evidence.game_id,
            not blockers,
            tuple(blockers),
            tuple(warnings),
            evidence.digest,
            report_digest,
            generated.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        )


def experiment_compatibility_from_service(
    service: Any,
    game_id: str,
    *,
    allowed_schema_fields: Sequence[str] | None = None,
) -> ExperimentCompatibilityReport:
    allowed = set(allowed_schema_fields) if allowed_schema_fields is not None else None
    experiments = [
        experiment for experiment in service.experiments() if experiment.game_id == game_id
    ]
    incompatible: list[str] = []
    invalid_results: list[str] = []
    blockers: list[str] = []
    for experiment in experiments:
        for variant in experiment.variants:
            payload_keys = set(variant.payload)
            if not payload_keys <= set(experiment.schema_fields) or (
                allowed is not None and not payload_keys <= allowed
            ):
                incompatible.append(f"{experiment.experiment_id}:{variant.name}")
        analysis = service.analysis(experiment.experiment_id)
        ratio = analysis.get("sample_ratio", {})
        mismatch = bool(ratio.get("mismatch")) if isinstance(ratio, Mapping) else False
        if (
            analysis.get("data_quality_invalid")
            or int(analysis.get("late_exposures", 0)) > 0
            or mismatch
        ):
            invalid_results.append(experiment.experiment_id)
    if incompatible:
        blockers.append("experiment_variant_fields_incompatible")
    if invalid_results:
        blockers.append("experiment_results_invalid")
    return ExperimentCompatibilityReport(
        tuple(experiment.experiment_id for experiment in experiments),
        tuple(incompatible),
        tuple(invalid_results),
        tuple(blockers),
        len(experiments),
    )


def monetization_safety_from_services(
    ads: Any,
    offers: Any,
    purchases: Any,
    game_id: str,
    *,
    ads_policy_passed: bool = True,
    offers_policy_passed: bool = True,
) -> MonetizationSafetyReport:
    blockers: list[str] = []
    kill_switches_ready = callable(getattr(ads, "kill_switch", None)) and callable(
        getattr(offers, "kill_switch", None)
    )
    if not kill_switches_ready:
        blockers.append("kill_switch_unavailable")
    reconciliation_ok = False
    if purchases is not None:
        try:
            reconciliation_ok = bool(purchases.reconcile(game_id=game_id).ok)
        except Exception:
            reconciliation_ok = False
    if not reconciliation_ok:
        blockers.append("purchase_reconciliation_failed")
    if ads is not None:
        for placement in ads.placements():
            if placement.game_id == game_id and (
                not placement.placement_id or placement.format not in {"rewarded", "interstitial"}
            ):
                ads_policy_passed = False
                blockers.append("ad_placement_policy_failed")
    if offers is not None:
        for offer in offers.offers():
            if offer.game_id == game_id and (not offer.offer_id or not offer.product_ids):
                offers_policy_passed = False
                blockers.append("offer_policy_failed")
    return MonetizationSafetyReport(
        ads_policy_passed,
        offers_policy_passed,
        kill_switches_ready,
        reconciliation_ok,
        tuple(sorted(set(blockers))),
    )
