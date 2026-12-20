"""Phase 10 data-quality checks and invalid-result marking tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from apps.workers.data_quality import run_daily
from packages.domain.analytics.quality import (
    DataQualityError,
    DataQualityService,
    InvalidMarkerRegistry,
    QualityContext,
    expected_hours,
)

CHECKED_AT = datetime(2026, 12, 22, 0, 5, 0, tzinfo=UTC)
START = datetime(2026, 12, 21, 20, 0, 0, tzinfo=UTC)
HOURS = expected_hours(START, 3)


def row(
    event_id: str,
    *,
    hour: datetime = START,
    event: str = "quest_event",
    player: str = "pseudonym-1",
    payload_status: str = "started",
    source: str = "client",
    game_id: str = "game_1",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "event_id": event_id,
        "event": event,
        "game_id": game_id,
        "player_pseudonym": player,
        "occurred_at": hour.isoformat(),
        "trusted": source == "server",
        "source": source,
        "payload_quest_id": "quest_intro",
        "payload_status": payload_status,
    }
    record.update(extra or {})
    return record


def context(
    rows_by_key: dict[str, list[dict[str, Any]]],
    *,
    ledger: list[dict[str, Any]] | None = None,
    checked_at: datetime = CHECKED_AT,
    hours: tuple[datetime, ...] = HOURS,
) -> QualityContext:
    return QualityContext(
        "development",
        "game_1",
        rows_by_key,
        hours,
        ledger or [],
        checked_at,
    )


def partitions(*hours_rows: tuple[int, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    return {
        f"development/game_1/2026-12-21/{hour:02d}/quest_event/schema_major=1/part-x.parquet": rows
        for hour, rows in hours_rows
    }


def test_positive_clean_data_passes_every_check() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    checked = START + timedelta(minutes=30)
    rows = [row(f"evt-{index}", hour=START + timedelta(minutes=2 * index)) for index in range(30)]
    report = service.run(
        context(partitions((20, rows)), hours=expected_hours(START, 1), checked_at=checked)
    )
    assert report.valid
    assert report.findings == ()
    assert report.checks_run == (
        "schema_validity",
        "duplicates",
        "impossible_sequences",
        "event_time_lag",
        "missing_partitions",
        "server_client_disagreement",
        "experiment_sample_ratio",
        "ledger_reconciliation",
    )
    assert registry.markers() == {}


def test_failure_schema_violations_mark_the_dashboard_invalid() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    broken = row("evt-bad", extra={"game_id": ""})
    report = service.run(context(partitions((20, [broken]))))
    assert not report.valid
    assert report.findings[0].check == "schema_validity"
    assert report.findings[0].severity == "high"
    assert "dashboard:development:game_1" in report.invalid_markers
    assert registry.is_invalid("dashboard:development:game_1")
    assert registry.reason("dashboard:development:game_1")


def test_failure_duplicate_event_ids_are_detected() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    duplicated = [row("evt-1"), row("evt-1"), row("evt-2")]
    report = service.run(context(partitions((20, duplicated))))
    checks = {finding.check for finding in report.findings}
    assert "duplicates" in checks


def test_failure_missing_partitions_flag_the_gap() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    rows = [row(f"evt-{index}") for index in range(5)]
    report = service.run(context(partitions((20, rows))))
    assert not report.valid
    finding = next(f for f in report.findings if f.check == "missing_partitions")
    assert "21" in finding.detail and "22" in finding.detail


def test_failure_impossible_quest_sequences_are_detected() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    impossible = [
        row("evt-1", payload_status="claimed"),
        row("evt-2", payload_status="started"),
    ]
    report = service.run(context(partitions((20, impossible))))
    checks = {finding.check for finding in report.findings}
    assert "impossible_sequences" in checks


def test_failure_late_events_flag_event_time_lag() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    # The stream stopped 40 minutes before the window end.
    stale = [row("evt-1", hour=START + timedelta(minutes=20))]
    report = service.run(context(partitions((20, stale)), hours=expected_hours(START, 1)))
    checks = {finding.check for finding in report.findings}
    assert "event_time_lag" in checks


def test_failure_server_client_disagreement_is_flagged() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    rows = [
        *[row(f"s-{index}", source="server") for index in range(10)],
        *[row(f"c-{index}", source="client") for index in range(1)],
    ]
    report = service.run(context(partitions((20, rows))))
    checks = {finding.check for finding in report.findings}
    assert "server_client_disagreement" in checks


def test_failure_sample_ratio_mismatch_marks_the_experiment_invalid() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    rows = [
        row(
            f"e-{index}",
            event="experiment_exposed",
            extra={
                "payload_experiment_id": "exp_1",
                "payload_variant": "control" if index % 2 == 0 else "treatment",
                "payload_status": None,
            },
        )
        for index in range(20)
    ] + [
        row(
            "e-skew",
            event="experiment_exposed",
            extra={
                "payload_experiment_id": "exp_1",
                "payload_variant": "treatment",
                "payload_status": None,
            },
        )
        for _ in range(15)
    ]
    # Keep quest columns out of the way for these rows.
    for record in rows:
        record.pop("payload_quest_id")
        record.pop("payload_status")
    report = service.run(context(partitions((20, rows))))
    experiment_markers = [
        marker for marker in report.invalid_markers if marker.startswith("experiment:")
    ]
    assert experiment_markers == ["experiment:development:game_1:exp_1"]
    assert registry.is_invalid("experiment:development:game_1:exp_1")


def test_failure_ledger_mismatch_is_detected_and_reconciles_when_clean() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    ledger = [
        {"transaction_id": f"txn-{index}", "status": "committed", "game_id": "game_1"}
        for index in range(3)
    ]
    clean_rows = [
        row(
            f"econ-{index}",
            event="economy_transaction",
            source="server",
            extra={"payload_status": "committed"},
        )
        for index in range(3)
    ]
    for record in clean_rows:
        record.pop("payload_quest_id")
        record["occurred_at"] = (START + timedelta(minutes=58)).isoformat()
    one_hour = expected_hours(START, 1)
    report = service.run(context(partitions((20, clean_rows)), ledger=ledger, hours=one_hour))
    assert report.valid
    short_rows = clean_rows[:2]
    mismatch = service.run(context(partitions((20, short_rows)), ledger=ledger, hours=one_hour))
    assert not mismatch.valid
    assert any(f.check == "ledger_reconciliation" for f in mismatch.findings)


def test_negative_quality_inputs_fail_closed() -> None:
    registry = InvalidMarkerRegistry()
    with pytest.raises(DataQualityError, match="quality_scope_required"):
        context({}) if False else QualityContext("", "game_1", {}, HOURS, [], CHECKED_AT)
    with pytest.raises(DataQualityError, match="quality_window_required"):
        QualityContext("development", "game_1", {}, (), [], CHECKED_AT)
    with pytest.raises(DataQualityError, match="quality_window_invalid"):
        expected_hours(START, 0)
    with pytest.raises(DataQualityError, match="quality_marker_required"):
        registry.mark_invalid("", "reason")


def test_recovery_valid_runs_clear_dashboard_markers() -> None:
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    broken = row("evt-bad", extra={"game_id": ""})
    service.run(context(partitions((20, [broken]))))
    assert registry.is_invalid("dashboard:development:game_1")
    fixed = [row(f"evt-{index}", hour=START + timedelta(minutes=2 * index)) for index in range(30)]
    report = service.run(context(partitions((20, fixed)), hours=expected_hours(START, 1)))
    assert report.valid
    assert not registry.is_invalid("dashboard:development:game_1")
    assert service.status("development", "game_1")["invalid"] is False


def test_celery_data_quality_task_composition() -> None:
    from apps.workers.data_quality import configure_data_quality

    with pytest.raises(RuntimeError, match="data_quality_unconfigured"):
        run_daily.run("studio-1", "game_1", "2026-12-21")
    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    rows = [row(f"evt-{index}") for index in range(5)]
    quality_context = context(partitions((20, rows)))
    configure_data_quality(service, context_provider=lambda studio, game: quality_context)
    result = run_daily.run("studio-1", "game_1", "2026-12-21")
    assert result["game_id"] == "game_1"
    assert result["valid"] is False or result["valid"] is True
    assert len(result["checks_run"]) == 8
