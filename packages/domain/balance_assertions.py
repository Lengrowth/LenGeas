"""Measurable balance assertions with ranges, cohorts, CIs, and effect sizes."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation, localcontext
from typing import Any

from packages.domain.simulation_spec import REQUIRED_METRICS
from packages.runtime.src.lengeas_runtime.serialization import canonical_bytes

SEVERITIES = ("blocking", "warning")
PERCENTILES = ("mean", "p50", "p90", "p95", "p99", "min", "max", "sum")
_PRECISION = Decimal("0.000001")
_Z_95 = Decimal("1.96")
_ALLOWED_TARGET_FIELDS = frozenset(
    {
        "assertion_id",
        "metric",
        "cohort",
        "percentile",
        "dimension",
        "min_value",
        "max_value",
        "min_sample_size",
        "severity",
        "baseline_result_digest",
        "effect_size_limit",
        "description",
    }
)


class BalanceAssertionError(ValueError):
    """A balance target or report violated its measurable contract."""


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
            raise BalanceAssertionError(code)
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise BalanceAssertionError(code) from error
    if not parsed.is_finite():
        raise BalanceAssertionError(code)
    return parsed


@dataclass(frozen=True, slots=True)
class BaselineResult:
    """A digest-addressed simulation aggregate used as the comparison baseline."""

    result_digest: str
    aggregate: Mapping[str, Any]

    def __post_init__(self) -> None:
        if len(self.result_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.result_digest
        ):
            raise BalanceAssertionError("baseline_digest_invalid")


@dataclass(frozen=True, slots=True)
class BalanceTarget:
    """A measurable definition target: range, cohort, percentile, sample, severity."""

    assertion_id: str
    metric: str
    cohort: str = "overall"
    percentile: str = "mean"
    dimension: str | None = None
    min_value: Decimal | None = None
    max_value: Decimal | None = None
    min_sample_size: int = 1
    severity: str = "blocking"
    baseline_result_digest: str | None = None
    effect_size_limit: Decimal | None = None
    description: str = ""

    def __post_init__(self) -> None:
        if not self.assertion_id or len(self.assertion_id) > 128:
            raise BalanceAssertionError("assertion_id_invalid")
        if self.metric not in REQUIRED_METRICS:
            raise BalanceAssertionError("assertion_metric_not_registered")
        if not self.cohort:
            raise BalanceAssertionError("assertion_cohort_required")
        if self.percentile not in PERCENTILES:
            raise BalanceAssertionError("assertion_percentile_invalid")
        if self.severity not in SEVERITIES:
            raise BalanceAssertionError("assertion_severity_invalid")
        if self.min_sample_size < 1:
            raise BalanceAssertionError("assertion_sample_size_invalid")
        for name in ("min_value", "max_value", "effect_size_limit"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _decimal(value, "assertion_bound_invalid"))
        if self.min_value is None and self.max_value is None and self.effect_size_limit is None:
            raise BalanceAssertionError("assertion_bounds_required")
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise BalanceAssertionError("assertion_range_invalid")
        if self.effect_size_limit is not None and self.effect_size_limit < 0:
            raise BalanceAssertionError("assertion_effect_limit_invalid")
        if self.effect_size_limit is not None and self.baseline_result_digest is None:
            raise BalanceAssertionError("assertion_baseline_required")
        if self.baseline_result_digest is not None and (
            len(self.baseline_result_digest) != 64
            or any(c not in "0123456789abcdef" for c in self.baseline_result_digest)
        ):
            raise BalanceAssertionError("assertion_baseline_digest_invalid")

    def as_dict(self) -> dict[str, Any]:
        return {
            "assertion_id": self.assertion_id,
            "metric": self.metric,
            "cohort": self.cohort,
            "percentile": self.percentile,
            "dimension": self.dimension,
            "min_value": _q(self.min_value) if self.min_value is not None else None,
            "max_value": _q(self.max_value) if self.max_value is not None else None,
            "min_sample_size": self.min_sample_size,
            "severity": self.severity,
            "baseline_result_digest": self.baseline_result_digest,
            "effect_size_limit": (
                _q(self.effect_size_limit) if self.effect_size_limit is not None else None
            ),
            "description": self.description,
        }


@dataclass(frozen=True, slots=True)
class AssertionResult:
    assertion_id: str
    metric: str
    cohort: str
    percentile: str
    dimension: str | None
    status: str
    severity: str
    observed_value: str | None
    sample_size: int
    confidence_interval: tuple[str, str] | None
    baseline_result_digest: str | None
    effect_size: str | None
    relative_effect: str | None
    approval_comment: str | None
    publication_blocking: bool
    code: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "assertion_id": self.assertion_id,
            "metric": self.metric,
            "cohort": self.cohort,
            "percentile": self.percentile,
            "dimension": self.dimension,
            "status": self.status,
            "severity": self.severity,
            "observed_value": self.observed_value,
            "sample_size": self.sample_size,
            "confidence_interval": (
                list(self.confidence_interval) if self.confidence_interval is not None else None
            ),
            "baseline_result_digest": self.baseline_result_digest,
            "effect_size": self.effect_size,
            "relative_effect": self.relative_effect,
            "approval_comment": self.approval_comment,
            "publication_blocking": self.publication_blocking,
            "code": self.code,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class AssertionReport:
    results: tuple[AssertionResult, ...]
    publication_blocked: bool
    digest: str
    approval_comments: Mapping[str, str] = field(default_factory=dict)

    @property
    def blocking_failures(self) -> tuple[str, ...]:
        return tuple(
            result.assertion_id
            for result in self.results
            if result.status == "fail" or result.publication_blocking
        )

    @property
    def warnings_unapproved(self) -> tuple[str, ...]:
        return tuple(
            result.assertion_id
            for result in self.results
            if result.status == "warn" and result.publication_blocking
        )

    @property
    def counts(self) -> dict[str, int]:
        counts = {"pass": 0, "warn": 0, "fail": 0}
        for result in self.results:
            counts[result.status] = counts.get(result.status, 0) + 1
        return counts

    def as_dict(self) -> dict[str, Any]:
        return {
            "results": [result.as_dict() for result in self.results],
            "publication_blocked": self.publication_blocked,
            "blocking_failures": list(self.blocking_failures),
            "warnings_unapproved": list(self.warnings_unapproved),
            "counts": self.counts,
            "digest": self.digest,
        }


def _extract_summary(
    aggregate: Mapping[str, Any],
    *,
    cohort: str,
    metric: str,
    dimension: str | None,
) -> Mapping[str, Any] | None:
    if cohort == "overall":
        raw = aggregate.get("overall")
        if not isinstance(raw, Mapping):
            return None
        section: Mapping[str, Any] = raw
    else:
        cohorts = aggregate.get("cohorts")
        if not isinstance(cohorts, Mapping) or cohort not in cohorts:
            return None
        candidate = cohorts[cohort]
        if not isinstance(candidate, Mapping):
            return None
        section = candidate
    value = section.get(metric)
    if value is None:
        return None
    if dimension is not None:
        if not isinstance(value, Mapping) or dimension not in value:
            return None
        nested = value[dimension]
        if not isinstance(nested, Mapping):
            return None
        return nested
    if isinstance(value, Mapping):
        return value
    return {"mean": value, "count": section.get("sample_count", 0)}


def _extract_observed(
    aggregate: Mapping[str, Any],
    *,
    cohort: str,
    metric: str,
    percentile: str,
    dimension: str | None,
) -> tuple[Decimal | None, int, Mapping[str, Any] | None]:
    summary = _extract_summary(aggregate, cohort=cohort, metric=metric, dimension=dimension)
    if summary is None:
        return None, 0, None
    if cohort == "overall":
        overall = aggregate.get("overall")
        sample_size = int(overall.get("sample_count", 0)) if isinstance(overall, Mapping) else 0
    else:
        cohorts = aggregate.get("cohorts")
        section = cohorts.get(cohort) if isinstance(cohorts, Mapping) else None
        sample_size = int(section.get("sample_count", 0)) if isinstance(section, Mapping) else 0
    summary_count = summary.get("count")
    if isinstance(summary_count, int) and not isinstance(summary_count, bool):
        sample_size = max(0, summary_count)
    if "rate" in summary and percentile not in summary:
        raw = summary["rate"]
    elif percentile in summary:
        raw = summary[percentile]
    elif "mean" in summary:
        raw = summary["mean"]
    else:
        raw = None
    if raw is None or isinstance(raw, Mapping) or isinstance(raw, list):
        return None, sample_size, summary
    try:
        observed = _decimal(raw, "assertion_observed_invalid")
    except BalanceAssertionError:
        return None, sample_size, summary
    return observed, sample_size, summary


def _confidence_interval(
    observed: Decimal, summary: Mapping[str, Any] | None, sample_size: int
) -> tuple[str, str] | None:
    if summary is None or sample_size < 2:
        return None
    with localcontext() as context:
        context.prec = 28
        if "stddev" in summary and "mean" in summary:
            try:
                stddev = _decimal(summary["stddev"], "assertion_summary_invalid")
                mean = _decimal(summary["mean"], "assertion_summary_invalid")
            except BalanceAssertionError:
                return None
            half = _Z_95 * stddev / Decimal(sample_size).sqrt()
            return _q(mean - half), _q(mean + half)
        if "rate" in summary:
            try:
                rate = _decimal(summary["rate"], "assertion_summary_invalid")
            except BalanceAssertionError:
                return None
            variance = rate * (Decimal(1) - rate)
            if variance <= 0:
                return _q(rate), _q(rate)
            half = _Z_95 * (variance / Decimal(sample_size)).sqrt()
            return _q(rate - half), _q(rate + half)
    del observed
    return None


def _effect_sizes(
    observed: Decimal,
    summary: Mapping[str, Any] | None,
    baseline_observed: Decimal,
    baseline_summary: Mapping[str, Any] | None,
) -> tuple[str | None, str | None]:
    relative: str | None = None
    if baseline_observed != 0:
        relative = _q((observed - baseline_observed) / abs(baseline_observed))
    effect: str | None = None
    if (
        summary is not None
        and baseline_summary is not None
        and "stddev" in summary
        and "stddev" in baseline_summary
    ):
        try:
            first = _decimal(summary["stddev"], "assertion_summary_invalid")
            second = _decimal(baseline_summary["stddev"], "assertion_summary_invalid")
        except BalanceAssertionError:
            return effect, relative
        with localcontext() as context:
            context.prec = 28
            pooled = ((first * first + second * second) / Decimal(2)).sqrt()
            if pooled > 0:
                effect = _q((observed - baseline_observed) / pooled)
    return effect, relative


def evaluate_assertion(
    target: BalanceTarget,
    aggregate: Mapping[str, Any],
    *,
    baseline: BaselineResult | None = None,
    approval_comment: str | None = None,
) -> AssertionResult:
    observed, sample_size, summary = _extract_observed(
        aggregate,
        cohort=target.cohort,
        metric=target.metric,
        percentile=target.percentile,
        dimension=target.dimension,
    )
    status = "pass"
    code = "pass"
    message = "Assertion satisfied."
    if observed is None:
        status = "fail" if target.severity == "blocking" else "warn"
        code = "metric_missing"
        message = f"Metric {target.metric} is absent for cohort {target.cohort}."
    elif sample_size < target.min_sample_size:
        status = "fail" if target.severity == "blocking" else "warn"
        code = "insufficient_sample"
        message = f"Sample size {sample_size} is below required minimum {target.min_sample_size}."
    else:
        if target.min_value is not None and observed < target.min_value:
            status = "fail" if target.severity == "blocking" else "warn"
            code = "below_minimum"
            message = f"{observed} is below minimum {target.min_value}."
        elif target.max_value is not None and observed > target.max_value:
            status = "fail" if target.severity == "blocking" else "warn"
            code = "above_maximum"
            message = f"{observed} is above maximum {target.max_value}."
    effect: str | None = None
    relative: str | None = None
    baseline_digest: str | None = target.baseline_result_digest
    if baseline is not None or target.baseline_result_digest is not None:
        if baseline is None:
            status = "fail" if target.severity == "blocking" else "warn"
            code = "baseline_missing"
            message = "Baseline result is required for this assertion."
        elif (
            target.baseline_result_digest is not None
            and baseline.result_digest != target.baseline_result_digest
        ):
            status = "fail" if target.severity == "blocking" else "warn"
            code = "baseline_digest_mismatch"
            message = "Baseline digest does not match the digest-addressed result."
        elif observed is not None:
            baseline_digest = baseline.result_digest
            baseline_observed, _, baseline_summary = _extract_observed(
                baseline.aggregate,
                cohort=target.cohort,
                metric=target.metric,
                percentile=target.percentile,
                dimension=target.dimension,
            )
            if baseline_observed is None:
                status = "fail" if target.severity == "blocking" else "warn"
                code = "baseline_metric_missing"
                message = "Baseline aggregate lacks the asserted metric."
            else:
                effect, relative = _effect_sizes(
                    observed, summary, baseline_observed, baseline_summary
                )
                if target.effect_size_limit is not None:
                    if effect is None:
                        status = "fail" if target.severity == "blocking" else "warn"
                        code = "effect_size_unavailable"
                        message = "Effect size could not be computed for the effect-size limit."
                    elif abs(Decimal(effect)) > target.effect_size_limit:
                        status = "fail" if target.severity == "blocking" else "warn"
                        code = "effect_size_exceeded"
                        message = f"Effect size {effect} exceeds limit {target.effect_size_limit}."
    blocking = status == "fail" or (status == "warn" and not approval_comment)
    interval = (
        _confidence_interval(observed, summary, sample_size) if observed is not None else None
    )
    return AssertionResult(
        target.assertion_id,
        target.metric,
        target.cohort,
        target.percentile,
        target.dimension,
        status,
        target.severity,
        _q(observed) if observed is not None else None,
        sample_size,
        interval,
        baseline_digest,
        effect,
        relative,
        approval_comment if status == "warn" else None,
        blocking,
        code,
        message,
    )


def evaluate_assertions(
    targets: Sequence[BalanceTarget],
    aggregate: Mapping[str, Any],
    *,
    baseline: BaselineResult | None = None,
    approval_comments: Mapping[str, str] | None = None,
) -> AssertionReport:
    if not targets:
        raise BalanceAssertionError("assertions_required")
    identifiers = [target.assertion_id for target in targets]
    if len(set(identifiers)) != len(identifiers):
        raise BalanceAssertionError("assertion_id_duplicate")
    comments = dict(approval_comments or {})
    results = tuple(
        evaluate_assertion(
            target,
            aggregate,
            baseline=baseline,
            approval_comment=comments.get(target.assertion_id),
        )
        for target in targets
    )
    blocked = any(result.publication_blocking for result in results)
    payload = {
        "results": [result.as_dict() for result in results],
        "publication_blocked": blocked,
    }
    digest = hashlib.sha256(canonical_bytes(payload)).hexdigest()
    return AssertionReport(results, blocked, digest, comments)


def parse_balance_targets(items: Sequence[Mapping[str, Any]]) -> tuple[BalanceTarget, ...]:
    targets: list[BalanceTarget] = []
    for item in items:
        unknown = sorted(set(item) - _ALLOWED_TARGET_FIELDS)
        if unknown:
            raise BalanceAssertionError("assertion_unknown_field")
        try:
            targets.append(
                BalanceTarget(
                    assertion_id=str(item["assertion_id"]),
                    metric=str(item["metric"]),
                    cohort=str(item.get("cohort", "overall")),
                    percentile=str(item.get("percentile", "mean")),
                    dimension=(
                        str(item["dimension"]) if item.get("dimension") is not None else None
                    ),
                    min_value=item.get("min_value"),
                    max_value=item.get("max_value"),
                    min_sample_size=int(item.get("min_sample_size", 1)),
                    severity=str(item.get("severity", "blocking")),
                    baseline_result_digest=item.get("baseline_result_digest"),
                    effect_size_limit=item.get("effect_size_limit"),
                    description=str(item.get("description", "")),
                )
            )
        except BalanceAssertionError:
            raise
        except KeyError as error:
            raise BalanceAssertionError("assertion_field_missing") from error
        except (TypeError, ValueError) as error:
            raise BalanceAssertionError("assertion_field_invalid") from error
    return tuple(targets)
