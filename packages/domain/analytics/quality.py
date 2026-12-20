"""Daily data-quality checks and invalid-result marking."""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from packages.domain.ids import new_uuid7

SEVERITIES = ("high", "medium", "low")
QUEST_SEQUENCE = ("started", "objective_completed", "completed", "claimed")
SRM_TOLERANCE = 0.05


class DataQualityError(ValueError):
    """A data-quality run violated its input or marking contract."""


@dataclass(frozen=True, slots=True)
class QualityFinding:
    check: str
    severity: str
    detail: str
    affected: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise DataQualityError("quality_severity_invalid")


@dataclass(frozen=True, slots=True)
class QualityReport:
    run_id: str
    checked_at: datetime
    checks_run: tuple[str, ...]
    findings: tuple[QualityFinding, ...]
    valid: bool

    @property
    def invalid_markers(self) -> tuple[str, ...]:
        return tuple(marker for finding in self.findings for marker in finding.affected)


class InvalidMarkerRegistry:
    """Dashboards and experiment results marked invalid by failed checks."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._markers: dict[str, str] = {}  # marker -> reason

    def mark_invalid(self, marker: str, reason: str) -> None:
        if not marker:
            raise DataQualityError("quality_marker_required")
        with self._lock:
            self._markers[marker] = reason

    def clear(self, marker: str) -> None:
        with self._lock:
            self._markers.pop(marker, None)

    def is_invalid(self, marker: str) -> bool:
        with self._lock:
            return marker in self._markers

    def reason(self, marker: str) -> str | None:
        with self._lock:
            return self._markers.get(marker)

    def markers(self) -> dict[str, str]:
        with self._lock:
            return dict(self._markers)


@dataclass(frozen=True, slots=True)
class QualityContext:
    """Inputs for one daily run over one game and hourly window."""

    environment: str
    game_id: str
    partition_rows: Mapping[str, Sequence[Mapping[str, Any]]]  # object_key -> rows
    expected_hours: tuple[datetime, ...]
    ledger_transactions: Sequence[Mapping[str, Any]]
    checked_at: datetime
    lag_tolerance_seconds: int = 900

    def __post_init__(self) -> None:
        if not self.environment or not self.game_id:
            raise DataQualityError("quality_scope_required")
        if not self.expected_hours:
            raise DataQualityError("quality_window_required")


@dataclass(slots=True)
class _Accumulator:
    event_ids: Counter[str] = field(default_factory=Counter)
    player_ids: set[str] = field(default_factory=set)
    quest_order: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    economy_status: Counter[str] = field(default_factory=Counter)
    experiment_variants: Counter[str] = field(default_factory=Counter)
    max_occurred: datetime | None = None
    rows_checked: int = 0


class DataQualityService:
    """Schema, duplicate, lag, gap, sequence, SRM, and ledger checks."""

    def __init__(self, registry: InvalidMarkerRegistry) -> None:
        self._registry = registry

    def run(self, context: QualityContext) -> QualityReport:
        findings: list[QualityFinding] = []
        checks: list[str] = []
        accumulator = _Accumulator()
        self._check_schema(context, accumulator, findings)
        checks.append("schema_validity")
        self._check_duplicates(context, accumulator, findings)
        checks.append("duplicates")
        self._check_sequences(context, accumulator, findings)
        checks.append("impossible_sequences")
        self._check_event_time_lag(context, accumulator, findings)
        checks.append("event_time_lag")
        self._check_missing_partitions(context, findings)
        checks.append("missing_partitions")
        self._check_server_client_disagreement(context, accumulator, findings)
        checks.append("server_client_disagreement")
        self._check_sample_ratio(context, accumulator, findings)
        checks.append("experiment_sample_ratio")
        self._check_ledger_reconciliation(context, accumulator, findings)
        checks.append("ledger_reconciliation")
        report = QualityReport(
            new_uuid7(),
            context.checked_at,
            tuple(checks),
            tuple(findings),
            not findings,
        )
        for marker in report.invalid_markers:
            reason = next(
                finding.detail for finding in report.findings if marker in finding.affected
            )
            self._registry.mark_invalid(marker, reason)
        if report.valid:
            self._registry.clear(self._dashboard_marker(context))
        return report

    def _dashboard_marker(self, context: QualityContext) -> str:
        return f"dashboard:{context.environment}:{context.game_id}"

    def _experiment_marker(self, context: QualityContext, experiment_id: str) -> str:
        return f"experiment:{context.environment}:{context.game_id}:{experiment_id}"

    def _check_schema(
        self,
        context: QualityContext,
        accumulator: _Accumulator,
        findings: list[QualityFinding],
    ) -> None:
        """Required columns and basic types on every sampled row.

        Broken rows are counted as findings but never enter the
        accumulator, so the remaining checks reflect only valid rows.
        """
        problems: list[str] = []
        for object_key, rows in sorted(context.partition_rows.items()):
            for row in rows:
                accumulator.rows_checked += 1
                missing = [
                    column
                    for column in (
                        "event_id",
                        "event",
                        "game_id",
                        "player_pseudonym",
                        "occurred_at",
                    )
                    if not row.get(column)
                ]
                if missing or row.get("game_id") != context.game_id:
                    problems.append(f"{object_key}:{row.get('event_id', 'unknown')}")
                    continue
                accumulator.event_ids[str(row["event_id"])] += 1
                if str(row.get("source")) == "server":
                    accumulator.economy_status.update(
                        {str(row.get("payload_status", "unknown")): 1}
                        if row.get("event") == "economy_transaction"
                        else {}
                    )
                if row.get("event") == "experiment_exposed":
                    experiment = str(row.get("payload_experiment_id", ""))
                    variant = str(row.get("payload_variant", ""))
                    if experiment and variant:
                        accumulator.experiment_variants[f"{experiment}:{variant}"] += 1
                occurred = datetime.fromisoformat(str(row["occurred_at"]))
                if accumulator.max_occurred is None or occurred > accumulator.max_occurred:
                    accumulator.max_occurred = occurred
                accumulator.player_ids.add(str(row["player_pseudonym"]))
                if row.get("event") == "quest_event":
                    key = (str(row["player_pseudonym"]), str(row.get("payload_quest_id", "")))
                    accumulator.quest_order.setdefault(key, []).append(
                        str(row.get("payload_status", ""))
                    )
        if problems:
            findings.append(
                QualityFinding(
                    "schema_validity",
                    "high",
                    f"schema violations in {len(problems)} rows",
                    (self._dashboard_marker(context),),
                )
            )

    def _check_duplicates(
        self,
        context: QualityContext,
        accumulator: _Accumulator,
        findings: list[QualityFinding],
    ) -> None:
        duplicates = {
            event_id: count for event_id, count in accumulator.event_ids.items() if count > 1
        }
        if duplicates:
            findings.append(
                QualityFinding(
                    "duplicates",
                    "high",
                    f"duplicate event ids: {sorted(duplicates)[:5]}",
                    (self._dashboard_marker(context),),
                )
            )

    def _check_sequences(
        self,
        context: QualityContext,
        accumulator: _Accumulator,
        findings: list[QualityFinding],
    ) -> None:
        impossible: list[str] = []
        for (player, quest), statuses in accumulator.quest_order.items():
            seen_index = -1
            for status in statuses:
                if status not in QUEST_SEQUENCE:
                    continue
                index = QUEST_SEQUENCE.index(status)
                if index < seen_index:
                    impossible.append(f"{player}:{quest}:{status}")
                    break
                seen_index = index
        if impossible:
            findings.append(
                QualityFinding(
                    "impossible_sequences",
                    "high",
                    f"impossible quest sequences: {impossible[:5]}",
                    (self._dashboard_marker(context),),
                )
            )

    def _check_event_time_lag(
        self,
        context: QualityContext,
        accumulator: _Accumulator,
        findings: list[QualityFinding],
    ) -> None:
        """The stream must not stop before the end of the checked window."""
        if accumulator.max_occurred is None:
            return
        window_end = context.expected_hours[-1] + timedelta(hours=1)
        freshness = (window_end - accumulator.max_occurred).total_seconds()
        if freshness > context.lag_tolerance_seconds:
            findings.append(
                QualityFinding(
                    "event_time_lag",
                    "medium",
                    (
                        f"newest event trails the window end by {int(freshness)}s "
                        f"(tolerance {context.lag_tolerance_seconds}s)"
                    ),
                    (self._dashboard_marker(context),),
                )
            )

    def _check_missing_partitions(
        self, context: QualityContext, findings: list[QualityFinding]
    ) -> None:
        present_hours = {
            row_hour
            for object_key in context.partition_rows
            for row_hour in [self._hour_of_key(object_key)]
        }
        missing = [hour for hour in context.expected_hours if hour not in present_hours]
        if missing:
            findings.append(
                QualityFinding(
                    "missing_partitions",
                    "high",
                    f"missing hourly partitions: {[h.isoformat() for h in missing[:5]]}",
                    (self._dashboard_marker(context),),
                )
            )

    def _check_server_client_disagreement(
        self,
        context: QualityContext,
        accumulator: _Accumulator,
        findings: list[QualityFinding],
    ) -> None:
        del accumulator
        server_rows = 0
        client_rows = 0
        for rows in context.partition_rows.values():
            for row in rows:
                if row.get("event") != "quest_event":
                    continue
                if row.get("trusted") is True:
                    server_rows += 1
                else:
                    client_rows += 1
        if server_rows and client_rows:
            # A disagreement check needs the same metric measured twice;
            # quests measured by both sources must not diverge wildly.
            ratio = max(server_rows, client_rows) / min(server_rows, client_rows)
            if ratio > 3:
                findings.append(
                    QualityFinding(
                        "server_client_disagreement",
                        "medium",
                        f"server/client quest event counts diverge {ratio:.1f}x",
                        (self._dashboard_marker(context),),
                    )
                )

    def _check_sample_ratio(
        self,
        context: QualityContext,
        accumulator: _Accumulator,
        findings: list[QualityFinding],
    ) -> None:
        by_experiment: dict[str, Counter[str]] = {}
        for key, count in accumulator.experiment_variants.items():
            experiment, variant = key.split(":", 1)
            by_experiment.setdefault(experiment, Counter())[variant] = count
        for experiment, variants in sorted(by_experiment.items()):
            total = sum(variants.values())
            expected = total / max(len(variants), 1)
            if expected == 0:
                continue
            deviation = max(abs(count - expected) / expected for count in variants.values())
            if deviation > SRM_TOLERANCE:
                findings.append(
                    QualityFinding(
                        "experiment_sample_ratio",
                        "high",
                        f"sample-ratio mismatch for {experiment}: deviation {deviation:.2%}",
                        (
                            self._experiment_marker(context, experiment),
                            self._dashboard_marker(context),
                        ),
                    )
                )

    def _check_ledger_reconciliation(
        self,
        context: QualityContext,
        accumulator: _Accumulator,
        findings: list[QualityFinding],
    ) -> None:
        """Analytics economy totals reconcile against the Phase 06 ledger."""
        analytics_committed = accumulator.economy_status.get("committed", 0)
        ledger_committed = sum(
            1
            for transaction in context.ledger_transactions
            if str(transaction.get("status", "")) == "committed"
            and str(transaction.get("game_id", "")) == context.game_id
        )
        if analytics_committed != ledger_committed:
            findings.append(
                QualityFinding(
                    "ledger_reconciliation",
                    "high",
                    (
                        f"analytics committed {analytics_committed} but ledger has "
                        f"{ledger_committed}"
                    ),
                    (self._dashboard_marker(context),),
                )
            )

    @staticmethod
    def _hour_of_key(object_key: str) -> datetime:
        parts = object_key.split("/")
        return datetime.fromisoformat(f"{parts[2]}T{int(parts[3]):02d}:00:00+00:00")

    def status(self, environment: str, game_id: str) -> dict[str, Any]:
        marker = f"dashboard:{environment}:{game_id}"
        return {
            "dashboard": marker,
            "invalid": self._registry.is_invalid(marker),
            "reason": self._registry.reason(marker),
        }


def expected_hours(start: datetime, hours: int) -> tuple[datetime, ...]:
    if hours < 1:
        raise DataQualityError("quality_window_invalid")
    return tuple(start + timedelta(hours=index) for index in range(hours))


def rows_from_partitions(
    partitions: Iterable[tuple[str, Sequence[Mapping[str, Any]]]],
) -> dict[str, list[Mapping[str, Any]]]:
    return {object_key: list(rows) for object_key, rows in partitions}
