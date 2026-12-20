"""Integration: injected analytics failures produce the quality report."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from packages.domain.analytics import (
    AnalyticsIngestor,
    InMemoryAnalyticsStore,
    InMemoryEventDedupe,
    PartitionPublisher,
    load_analytics_catalog,
)
from packages.domain.analytics.partitions import read_partition
from packages.domain.analytics.quality import (
    DataQualityService,
    InvalidMarkerRegistry,
    QualityContext,
    expected_hours,
)

START = datetime(2026, 12, 21, 20, 0, 0, tzinfo=UTC)
CATALOG = load_analytics_catalog()
SECRET = b"quality-secret"


def raw(event_id: str, *, hour: datetime = START, **overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "event_id": event_id,
        "event": "quest_event",
        "environment": "development",
        "game_id": "game_1",
        "player_id": "player-1",
        "occurred_at": hour,
        "source": "client",
        "payload": {"quest_id": "quest_intro", "status": "started"},
    }
    record.update(overrides)
    return record


def test_injected_failures_produce_the_full_quality_report() -> None:
    """PII, duplicates, schema faults, gaps, SRM, and ledger mismatches."""
    ingestor = AnalyticsIngestor(CATALOG, InMemoryEventDedupe(), secret_provider=lambda: SECRET)
    store = InMemoryAnalyticsStore()
    publisher = PartitionPublisher(store, environment="development")

    # 1. Injected PII never reaches the lake at all.
    with __import__("pytest").raises(Exception, match="analytics_pii_forbidden"):
        ingestor.ingest(
            raw("pii-1", payload={"quest_id": "q", "status": "s", "user_email": "x@y.z"})
        )

    # 2. A duplicated event is rejected at ingestion; a hand-injected
    #    duplicate row (corrupt partition) must be caught by the check.
    healthy = [
        ingestor.ingest(raw(f"evt-{index}", hour=START + timedelta(minutes=index)))
        for index in range(30)
    ]
    late = [ingestor.ingest(raw("late-1", hour=START + timedelta(minutes=5)))]
    manifests = publisher.publish(healthy + late)
    assert len(manifests) == 1
    rows = read_partition(store, manifests[0].object_key)
    corrupted_key = manifests[0].object_key

    # 3. Inject a bad-schema row and a duplicate event id into the window.
    bad_schema = dict(rows[0])
    bad_schema["event_id"] = "bad-schema-row"
    bad_schema["game_id"] = ""
    duplicate_row = dict(rows[1])
    partition_rows: dict[str, list[dict[str, Any]]] = {
        corrupted_key: rows + [bad_schema, duplicate_row]
    }

    # 5. Sample-ratio mismatch: one experiment variant overexposed.
    experiment_rows = [
        ingestor.ingest(
            raw(
                f"exp-{index}",
                event="experiment_exposed",
                payload={
                    "experiment_id": "exp_1",
                    "variant": "control" if index % 2 == 0 else "treatment",
                    "layer": "core",
                },
            )
        )
        for index in range(20)
    ]
    experiment_rows += [
        ingestor.ingest(
            raw(
                f"exp-skew-{index}",
                event="experiment_exposed",
                payload={"experiment_id": "exp_1", "variant": "treatment", "layer": "core"},
            )
        )
        for index in range(15)
    ]
    experiment_manifests = publisher.publish(experiment_rows)
    partition_rows[experiment_manifests[0].object_key] = read_partition(
        store, experiment_manifests[0].object_key
    )

    # 6. Ledger mismatch: the ledger disagrees with analytics.
    ledger = [
        {"transaction_id": f"txn-{index}", "status": "committed", "game_id": "game_1"}
        for index in range(4)
    ]

    registry = InvalidMarkerRegistry()
    service = DataQualityService(registry)
    report = service.run(
        QualityContext(
            "development",
            "game_1",
            partition_rows,
            expected_hours(START, 1),
            ledger,
            START + timedelta(hours=2),
        )
    )
    checks = {finding.check for finding in report.findings}
    assert checks == {
        "schema_validity",
        "duplicates",
        "event_time_lag",
        "ledger_reconciliation",
        "experiment_sample_ratio",
    }
    assert not report.valid
    assert registry.is_invalid("dashboard:development:game_1")
    assert registry.is_invalid("experiment:development:game_1:exp_1")
    assert any(
        finding.detail.startswith("sample-ratio mismatch")
        for finding in report.findings
        if finding.check == "experiment_sample_ratio"
    )

    # 7. Missing partitions: a window with an absent hour flags the gap.
    gap_report = service.run(
        QualityContext(
            "development",
            "game_1",
            partition_rows,
            expected_hours(START, 2),
            ledger,
            START + timedelta(hours=3),
        )
    )
    assert any(f.check == "missing_partitions" for f in gap_report.findings)

    # 8. A clean rerun over healthy data clears the dashboard marker.
    clean_rows = {
        manifests[0].object_key: [
            dict(row)
            for row in rows
            if row["event_id"] not in {rows[0]["event_id"], rows[1]["event_id"]}
        ]
    }
    for row in clean_rows[manifests[0].object_key]:
        row["occurred_at"] = (START + timedelta(minutes=55)).isoformat()
    clean_report = service.run(
        QualityContext(
            "development",
            "game_1",
            clean_rows,
            expected_hours(START, 1),
            [],
            START + timedelta(hours=1),
        )
    )
    assert clean_report.valid
    assert not registry.is_invalid("dashboard:development:game_1")
    # Experiment markers persist until the experiment itself reruns clean.
    assert registry.is_invalid("experiment:development:game_1:exp_1")
