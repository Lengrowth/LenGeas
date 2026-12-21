"""Phase 11 balance assertion pass/warn/fail, CI, effect-size, and gating tests."""

from __future__ import annotations

from decimal import Decimal

import pytest

from packages.domain.balance_assertions import (
    BalanceAssertionError,
    BalanceTarget,
    BaselineResult,
    evaluate_assertion,
    evaluate_assertions,
    parse_balance_targets,
)
from packages.domain.simulation_spec import (
    REQUIRED_METRICS,
    AdBehavior,
    NetworkBehavior,
    PaymentBehavior,
    SessionSchedule,
    SimulationBudget,
    SimulationSpec,
    default_profile_catalog,
)
from packages.simulation import SimulationRunner


def spec(**overrides: object) -> SimulationSpec:
    defaults: dict[str, object] = {
        "engine_digest": "a" * 64,
        "schema_digest": "b" * 64,
        "definition_digest": "c" * 64,
        "module_digests": {"idle": "d" * 64},
        "save_schema_version": 1,
        "strategy_version": "2026-12",
        "profiles": default_profile_catalog(),
        "cohort_size": 2,
        "seeds": (0x9E3779B97F4A7C15,),
        "simulated_hours": 24,
        "schedule": SessionSchedule(active_hours=(9,), days=1),
        "network": NetworkBehavior(),
        "payment": PaymentBehavior(),
        "ad": AdBehavior(),
        "metrics": REQUIRED_METRICS,
        "budget": SimulationBudget(),
    }
    defaults.update(overrides)
    return SimulationSpec(**defaults)  # type: ignore[arg-type]


def aggregate() -> tuple[dict[str, object], str]:
    result = SimulationRunner().run(spec(), studio_id="studio-1", game_id="game_1")
    return dict(result.aggregate), result.result_digest


def test_positive_assertions_pass_with_ci_and_cohorts() -> None:
    data, digest = aggregate()
    report = evaluate_assertions(
        (
            BalanceTarget(
                "sessions_bounded",
                "session_count",
                min_value=Decimal(1),
                max_value=Decimal(10),
            ),
            BalanceTarget(
                "casual_first_action",
                "time_to_first_action",
                cohort="casual",
                percentile="p50",
                min_value=Decimal(0),
                max_value=Decimal(24),
                min_sample_size=2,
            ),
            BalanceTarget(
                "milestone_rate",
                "milestone_completion_rate",
                dimension="first_upgrade",
                min_value=Decimal("0.5"),
                max_value=Decimal(1),
            ),
        ),
        data,
    )
    assert report.publication_blocked is False
    assert report.counts == {"pass": 3, "warn": 0, "fail": 0}
    first = report.results[0]
    assert first.observed_value is not None
    assert first.confidence_interval is not None
    assert len(first.confidence_interval) == 2
    assert len(report.digest) == 64
    assert digest == digest


def test_failure_blocking_assertion_blocks_publication() -> None:
    data, _ = aggregate()
    target = BalanceTarget(
        "no_faucet",
        "resource_faucet",
        max_value=Decimal(0),
        severity="blocking",
    )
    result = evaluate_assertion(target, data)
    assert result.status == "fail"
    assert result.code == "above_maximum"
    assert result.publication_blocking is True
    report = evaluate_assertions((target,), data)
    assert report.publication_blocked is True
    assert report.blocking_failures == ("no_faucet",)


def test_warning_requires_approval_comment_to_unblock() -> None:
    data, _ = aggregate()
    target = BalanceTarget(
        "faucet_warning",
        "resource_faucet",
        max_value=Decimal(0),
        severity="warning",
    )
    blocked = evaluate_assertions((target,), data)
    assert blocked.publication_blocked is True
    assert blocked.warnings_unapproved == ("faucet_warning",)
    assert blocked.results[0].status == "warn"
    approved = evaluate_assertions(
        (target,), data, approval_comments={"faucet_warning": "accepted for launch event"}
    )
    assert approved.publication_blocked is False
    assert approved.results[0].approval_comment == "accepted for launch event"
    assert approved.results[0].publication_blocking is False


def test_failure_sample_size_and_missing_metric_fail_closed() -> None:
    data, _ = aggregate()
    small = evaluate_assertion(
        BalanceTarget(
            "too_small",
            "session_count",
            min_sample_size=1000,
            min_value=Decimal(1),
        ),
        data,
    )
    assert small.status == "fail"
    assert small.code == "insufficient_sample"
    missing = evaluate_assertion(
        BalanceTarget(
            "unknown_cohort",
            "session_count",
            cohort="whale",
            min_value=Decimal(0),
        ),
        data,
    )
    assert missing.status == "fail"
    assert missing.code == "metric_missing"


def test_positive_baseline_comparison_reports_effect_size_and_digest() -> None:
    data, digest = aggregate()
    baseline = BaselineResult(digest, data)
    target = BalanceTarget(
        "baseline_faucet",
        "resource_faucet",
        min_value=Decimal(0),
        baseline_result_digest=digest,
    )
    result = evaluate_assertion(target, data, baseline=baseline)
    assert result.status == "pass"
    assert result.baseline_result_digest == digest
    assert result.effect_size == "0"
    assert result.relative_effect == "0"
    mismatch = evaluate_assertion(
        BalanceTarget(
            "baseline_mismatch",
            "resource_faucet",
            min_value=Decimal(0),
            baseline_result_digest="f" * 64,
        ),
        data,
        baseline=baseline,
    )
    assert mismatch.status == "fail"
    assert mismatch.code == "baseline_digest_mismatch"
    missing = evaluate_assertion(
        BalanceTarget(
            "baseline_missing",
            "resource_faucet",
            min_value=Decimal(0),
            baseline_result_digest=digest,
        ),
        data,
    )
    assert missing.status == "fail"
    assert missing.code == "baseline_missing"


def test_failure_effect_size_limit_is_enforced() -> None:
    data, digest = aggregate()
    baseline_data = {
        **data,
        "overall": {
            **data["overall"],  # type: ignore[arg-type]
            "resource_faucet": {
                **data["overall"]["resource_faucet"],  # type: ignore[index]
                "mean": "1",
                "stddev": "0.1",
            },
        },
    }
    baseline = BaselineResult(digest, baseline_data)
    result = evaluate_assertion(
        BalanceTarget(
            "effect_limit",
            "resource_faucet",
            min_value=Decimal(0),
            baseline_result_digest=digest,
            effect_size_limit=Decimal("0.1"),
        ),
        data,
        baseline=baseline,
    )
    assert result.status == "fail"
    assert result.code == "effect_size_exceeded"
    assert result.effect_size is not None


def test_failure_effect_size_limit_requires_baseline_and_effect() -> None:
    with pytest.raises(BalanceAssertionError, match="assertion_baseline_required"):
        BalanceTarget(
            "effect_only",
            "resource_faucet",
            effect_size_limit=Decimal("0.5"),
        )
    data, digest = aggregate()
    baseline_data = {
        **data,
        "overall": {
            **data["overall"],  # type: ignore[arg-type]
            "resource_faucet": "100",
        },
    }
    baseline = BaselineResult(digest, baseline_data)
    target = BalanceTarget(
        "effect_unavailable",
        "resource_faucet",
        baseline_result_digest=digest,
        effect_size_limit=Decimal("0.5"),
    )
    result = evaluate_assertion(target, data, baseline=baseline)
    assert result.status == "fail"
    assert result.code == "effect_size_unavailable"
    assert result.publication_blocking is True


def test_failure_dimension_sample_size_uses_summary_count() -> None:
    aggregate_data = {
        "sample_count": 10,
        "overall": {
            "sample_count": 10,
            "milestone_percentiles": {
                "first_prestige": {
                    "count": 2,
                    "mean": "5",
                    "stddev": "1",
                    "p50": "5",
                    "p90": "5",
                    "p95": "5",
                    "p99": "5",
                    "min": "4",
                    "max": "6",
                    "sum": "10",
                }
            },
        },
        "cohorts": {},
    }
    result = evaluate_assertion(
        BalanceTarget(
            "prestige_sample",
            "milestone_percentiles",
            dimension="first_prestige",
            percentile="p50",
            min_sample_size=5,
            min_value=Decimal(0),
        ),
        aggregate_data,
    )
    assert result.sample_size == 2
    assert result.status == "fail"
    assert result.code == "insufficient_sample"


def test_negative_targets_and_parser_fail_closed() -> None:
    with pytest.raises(BalanceAssertionError, match="assertion_metric_not_registered"):
        BalanceTarget("x", "fun_factor", min_value=1)
    with pytest.raises(BalanceAssertionError, match="assertion_bounds_required"):
        BalanceTarget("x", "session_count")
    with pytest.raises(BalanceAssertionError, match="assertion_range_invalid"):
        BalanceTarget("x", "session_count", min_value=10, max_value=1)
    with pytest.raises(BalanceAssertionError, match="assertion_severity_invalid"):
        BalanceTarget("x", "session_count", min_value=1, severity="critical")
    with pytest.raises(BalanceAssertionError, match="assertion_percentile_invalid"):
        BalanceTarget("x", "session_count", min_value=1, percentile="median")
    with pytest.raises(BalanceAssertionError, match="assertion_sample_size_invalid"):
        BalanceTarget("x", "session_count", min_value=1, min_sample_size=0)
    with pytest.raises(BalanceAssertionError, match="baseline_digest_invalid"):
        BaselineResult("short", {})
    with pytest.raises(BalanceAssertionError, match="assertions_required"):
        evaluate_assertions((), {})
    data, _ = aggregate()
    duplicate = BalanceTarget("same", "session_count", min_value=1)
    with pytest.raises(BalanceAssertionError, match="assertion_id_duplicate"):
        evaluate_assertions((duplicate, duplicate), data)
    parsed = parse_balance_targets(
        [
            {
                "assertion_id": "parsed",
                "metric": "session_count",
                "min_value": "1",
                "max_value": 10,
                "severity": "warning",
            }
        ]
    )
    assert parsed[0].min_value == Decimal(1)
    with pytest.raises(BalanceAssertionError, match="assertion_unknown_field"):
        parse_balance_targets([{"assertion_id": "x", "metric": "session_count", "extra": 1}])
    with pytest.raises(BalanceAssertionError, match="assertion_field_missing"):
        parse_balance_targets([{"assertion_id": "x"}])
