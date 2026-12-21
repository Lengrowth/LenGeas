"""Studio view models for Phase 11 simulation, experiments, and monetization."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from packages.domain.balance_assertions import AssertionReport
from packages.domain.experiments import Experiment
from packages.domain.release_gate import ReleaseReport


def _as_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    if hasattr(value, "as_dict") and callable(value.as_dict):
        data = value.as_dict()
        if isinstance(data, Mapping):
            return {str(key): item for key, item in data.items()}
    if hasattr(value, "manifest") and callable(value.manifest):
        return {str(key): item for key, item in value.manifest().items()}
    return {}


def simulation_run_view(result: Any, *, include_aggregate: bool = False) -> dict[str, Any]:
    manifest = _as_mapping(result)
    artifacts = manifest.get("artifacts", {})
    artifact_rows = (
        [
            {
                "kind": str(kind),
                "digest": str(entry.get("digest", "")),
                "key": str(entry.get("key", "")),
                "spec_key": str(entry.get("spec_key", "")),
            }
            for kind, entry in sorted(artifacts.items())
            if isinstance(entry, Mapping)
        ]
        if isinstance(artifacts, Mapping)
        else []
    )
    runtime = manifest.get("runtime", {})
    runtime_view = dict(runtime) if isinstance(runtime, Mapping) else {}
    view: dict[str, Any] = {
        "spec_digest": manifest.get("spec_digest"),
        "result_digest": manifest.get("result_digest"),
        "status": manifest.get("status"),
        "completed_samples": manifest.get("completed_samples"),
        "total_samples": manifest.get("total_samples"),
        "artifacts": artifact_rows,
        "runtime": runtime_view,
        "cost_usd": runtime_view.get("estimated_cost_usd"),
        "cost_cap_usd": runtime_view.get("budget_cost_usd_cap"),
        "cached": manifest.get("cached", False),
    }
    if include_aggregate:
        view["aggregate"] = manifest.get("aggregate")
        view["sampled_trace"] = manifest.get("sampled_trace")
        view["environment"] = manifest.get("environment")
    return view


def assertion_report_view(report: AssertionReport) -> dict[str, Any]:
    return {
        "publication_blocked": report.publication_blocked,
        "digest": report.digest,
        "counts": report.counts,
        "blocking_failures": list(report.blocking_failures),
        "warnings_unapproved": list(report.warnings_unapproved),
        "results": [
            {
                "assertion_id": result.assertion_id,
                "metric": result.metric,
                "cohort": result.cohort,
                "percentile": result.percentile,
                "dimension": result.dimension,
                "status": result.status,
                "severity": result.severity,
                "observed_value": result.observed_value,
                "sample_size": result.sample_size,
                "confidence_interval": (
                    list(result.confidence_interval)
                    if result.confidence_interval is not None
                    else None
                ),
                "baseline_result_digest": result.baseline_result_digest,
                "effect_size": result.effect_size,
                "relative_effect": result.relative_effect,
                "approval_comment": result.approval_comment,
                "publication_blocking": result.publication_blocking,
                "code": result.code,
                "message": result.message,
            }
            for result in report.results
        ],
    }


def experiment_state_machine_view(experiment: Experiment) -> list[str]:
    if experiment.status == "draft":
        return ["start"]
    if experiment.status == "running":
        return ["stop", "close", "decide"]
    if experiment.status == "stopped":
        return ["close", "decide"]
    if experiment.status == "closed":
        return ["decide"]
    return []


def experiment_view(
    experiment: Experiment, *, analysis: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    view = experiment.as_dict()
    view["allowed_transitions"] = experiment_state_machine_view(experiment)
    if analysis is not None:
        view["analysis"] = dict(analysis)
    return view


def monetization_catalog_view(
    products: Sequence[Any],
    placements: Sequence[Any],
    offers: Sequence[Any],
) -> dict[str, Any]:
    return {
        "products": [
            product.as_dict() if hasattr(product, "as_dict") else dict(product)
            for product in products
        ],
        "ad_placements": [
            {
                **(placement.as_dict() if hasattr(placement, "as_dict") else dict(placement)),
                "kill_switch_action": "kill",
            }
            for placement in placements
        ],
        "offers": [
            {
                **(offer.as_dict() if hasattr(offer, "as_dict") else dict(offer)),
                "kill_switch_action": "kill",
            }
            for offer in offers
        ],
        "bounds": {
            "ad_frequency_cap_per_day_min": 1,
            "offer_price_amount_min": 0,
            "country_code_pattern": "^[A-Z]{2}$",
            "currency_pattern": "^[A-Z]{3}$",
        },
    }


def kill_switch_view(
    *,
    kind: str,
    object_id: str,
    killed: bool,
    actor: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "object_id": object_id,
        "killed": killed,
        "actor": actor,
        "reason": reason,
        "action": "kill",
    }


def release_gate_view(report: ReleaseReport) -> dict[str, Any]:
    view = report.as_dict()
    view["blocker_categories"] = sorted({finding.category for finding in report.blockers})
    view["warning_categories"] = sorted({finding.category for finding in report.warnings})
    return view


def saved_analytics_query_view(
    metrics: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    return {
        "queries": [
            {
                "name": str(metric.get("name", "")),
                "analytics_event": str(metric.get("analytics_event", "")),
                "aggregation": str(metric.get("aggregation", "")),
                "field": metric.get("field"),
                "dimension": metric.get("dimension"),
            }
            for metric in metrics
        ]
    }
