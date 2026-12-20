from __future__ import annotations

from datetime import UTC, datetime

import pytest

from packages.domain.sync_security import (
    FRAUD_SIGNALS,
    InMemoryQuarantineService,
    QuarantineError,
    detect_fraud_signals,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)


def test_all_documented_fraud_signals_are_detectable() -> None:
    detected = detect_fraud_signals(
        action_count=10_000,
        window_microseconds=60_000_000,
        device_count=12,
        signature_valid=False,
        definition_matches=False,
        clock_shift_microseconds=-1,
        repeated_rejections=5,
        seed_known=False,
        divergence_detected=True,
    )
    assert set(detected) == FRAUD_SIGNALS


def test_clean_play_detects_nothing() -> None:
    assert (
        detect_fraud_signals(
            action_count=100,
            window_microseconds=60_000_000,
            device_count=2,
            signature_valid=True,
            definition_matches=True,
            clock_shift_microseconds=1,
            repeated_rejections=0,
            seed_known=True,
        )
        == ()
    )


def test_quarantine_holds_disputed_value_without_granting() -> None:
    service = InMemoryQuarantineService()
    record = service.quarantine(
        player_id="player-1",
        signals=("value_divergence",),
        disputed_value={"gold": 9_999},
        now=NOW,
    )
    assert record.status == "open"
    assert record.support_reference
    assert service.record(record.reference).disputed_value == {"gold": 9_999}


def test_resolution_is_audited_and_terminal() -> None:
    service = InMemoryQuarantineService()
    record = service.quarantine(
        player_id="player-1",
        signals=("value_divergence",),
        disputed_value={"gold": 100},
        now=NOW,
    )
    resolved = service.resolve(record.reference, resolution="compensated via audit", now=NOW)
    assert resolved.status == "resolved"
    assert resolved.resolution == "compensated via audit"
    with pytest.raises(QuarantineError, match="quarantine_already_resolved"):
        service.resolve(record.reference, resolution="again")


def test_invalid_signals_are_rejected() -> None:
    service = InMemoryQuarantineService()
    with pytest.raises(QuarantineError, match="quarantine_signals_invalid"):
        service.quarantine(
            player_id="player-1",
            signals=("made_up_signal",),
            disputed_value={},
        )
    with pytest.raises(QuarantineError, match="quarantine_signals_invalid"):
        service.quarantine(player_id="player-1", signals=(), disputed_value={})


def test_unknown_reference_fails_closed() -> None:
    service = InMemoryQuarantineService()
    with pytest.raises(QuarantineError, match="quarantine_not_found"):
        service.resolve("missing", resolution="x")
    with pytest.raises(QuarantineError, match="quarantine_not_found"):
        service.record("missing")


def test_signal_recording_and_per_player_listing() -> None:
    service = InMemoryQuarantineService()
    service.record_signal(
        "clock_rollback",
        player_id="player-1",
        device_id="device-1",
        detail={"shift_ms": -5_000},
        now=NOW,
    )
    service.quarantine(
        player_id="player-1",
        signals=("clock_rollback",),
        disputed_value={"gold": 50},
        now=NOW,
    )
    service.quarantine(
        player_id="player-2",
        signals=("value_divergence",),
        disputed_value={},
        now=NOW,
    )
    assert len(service.records("player-1")) == 1
    assert len(service.records("player-2")) == 1
    assert [signal.code for signal in service.signals()] == ["clock_rollback"]
