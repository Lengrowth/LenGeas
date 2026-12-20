"""Data-quality Celery task on the canonical app."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from apps.workers.celery_app import celery_app
from packages.domain.analytics.quality import (
    DataQualityService,
    InvalidMarkerRegistry,
    QualityContext,
    QualityReport,
)

_composition: dict[str, Any] = {}


def configure_data_quality(
    service: DataQualityService,
    *,
    context_provider: Callable[[str, str], QualityContext],
) -> None:
    """Wire the quality service and the per-studio/game context provider."""
    _composition.update(service=service, context_provider=context_provider)


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.data_quality.daily",
    queue="maintenance",
    max_retries=3,
    retry_backoff=True,
    retry_backoff_max=300,
    soft_time_limit=900,
    time_limit=960,
)
def run_daily(self: Any, studio_id: str, game_id: str, date: str) -> dict[str, Any]:
    """Run the daily quality battery for one studio/game/day."""
    del self
    try:
        service = _composition["service"]
        provider = _composition["context_provider"]
    except KeyError as error:
        raise RuntimeError("data_quality_unconfigured") from error
    context = provider(studio_id, game_id)
    report: QualityReport = service.run(context)
    return {
        "run_id": report.run_id,
        "studio_id": studio_id,
        "game_id": game_id,
        "date": date,
        "checks_run": list(report.checks_run),
        "findings": [
            {
                "check": finding.check,
                "severity": finding.severity,
                "detail": finding.detail,
                "affected": list(finding.affected),
            }
            for finding in report.findings
        ],
        "valid": report.valid,
        "invalid_markers": list(report.invalid_markers),
    }


def registry_status(
    registry: InvalidMarkerRegistry, environment: str, game_id: str
) -> Mapping[str, Any]:
    service = DataQualityService(registry)
    return service.status(environment, game_id)
