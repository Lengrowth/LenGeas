from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.offline_progress import (
    OfflineProgressError,
    evaluate_offline_progress,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)


def test_aggregate_matches_tick_execution() -> None:
    result = evaluate_offline_progress(
        generators={"gold_per_day": 240},
        last_active_at=NOW - timedelta(days=2),
        now=NOW,
    )
    assert result.generated == {"gold_per_day": 480}
    assert result.ticks_equivalent == 2 * 86_400
    assert not result.clamped
    assert result.credited_microseconds == result.requested_microseconds


def test_thirty_day_platform_cap_is_enforced() -> None:
    result = evaluate_offline_progress(
        generators={"gold_per_day": 24},
        last_active_at=NOW - timedelta(days=45),
        now=NOW,
    )
    assert result.clamped
    assert result.credited_microseconds == 30 * 86_400_000_000
    assert result.generated == {"gold_per_day": 720}
    assert result.requested_microseconds == 45 * 86_400_000_000


def test_definition_cap_may_lower_the_platform_cap() -> None:
    result = evaluate_offline_progress(
        generators={"gold_per_day": 24},
        last_active_at=NOW - timedelta(days=10),
        now=NOW,
        definition_cap_days=7,
    )
    assert result.clamped
    assert result.generated == {"gold_per_day": 168}


def test_definition_cap_cannot_exceed_the_platform_cap() -> None:
    with pytest.raises(OfflineProgressError, match="definition_cap_invalid"):
        evaluate_offline_progress(
            generators={"gold_per_day": 24},
            last_active_at=NOW,
            now=NOW,
            definition_cap_days=31,
        )


def test_clock_rollback_credits_zero_and_reports_shift() -> None:
    result = evaluate_offline_progress(
        generators={"gold_per_day": 24},
        last_active_at=NOW + timedelta(hours=3),
        now=NOW,
    )
    assert result.credited_microseconds == 0
    assert result.clock_shift_microseconds == 3 * 3_600_000_000
    assert result.generated == {"gold_per_day": 0}


def test_receipt_digest_is_deterministic() -> None:
    first = evaluate_offline_progress(
        generators={"gold_per_day": 24},
        last_active_at=NOW - timedelta(days=1),
        now=NOW,
    )
    second = evaluate_offline_progress(
        generators={"gold_per_day": 24},
        last_active_at=NOW - timedelta(days=1),
        now=NOW,
    )
    assert first.receipt_digest == second.receipt_digest


def test_rounding_mismatch_between_aggregate_and_floored_ticks() -> None:
    with pytest.raises(OfflineProgressError, match="aggregate_tick_mismatch"):
        evaluate_offline_progress(
            generators={"gold_per_day": 3},
            last_active_at=NOW - timedelta(days=1),
            now=NOW,
            tick_microseconds=1,
            rounding="floor_per_tick",
        )


def test_carry_rounding_proves_tick_equivalence_for_fractional_rates() -> None:
    result = evaluate_offline_progress(
        generators={"gold_per_day": 3},
        last_active_at=NOW - timedelta(days=1),
        now=NOW,
        tick_microseconds=1,
        rounding="carry",
    )
    assert result.generated == {"gold_per_day": 3}


def test_unknown_rounding_mode_is_rejected() -> None:
    with pytest.raises(OfflineProgressError, match="rounding_mode_invalid"):
        evaluate_offline_progress(
            generators={"gold_per_day": 3},
            last_active_at=NOW,
            now=NOW,
            rounding="nearest",
        )


def test_tick_must_be_positive() -> None:
    with pytest.raises(OfflineProgressError, match="tick_invalid"):
        evaluate_offline_progress(
            generators={"gold_per_day": 3},
            last_active_at=NOW,
            now=NOW,
            tick_microseconds=0,
        )
