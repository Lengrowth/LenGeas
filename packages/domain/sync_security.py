"""Fraud signals, value quarantine, and audited support resolution."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7

FRAUD_SIGNALS = frozenset(
    {
        "impossible_action_rate",
        "invalid_device_signature",
        "definition_mismatch",
        "clock_rollback",
        "repeated_rejected_journal",
        "value_divergence",
        "device_fan_out",
        "unknown_seed",
    }
)
MAX_DEVICE_FAN_OUT = 8
MAX_ACTIONS_PER_MINUTE = 600
QUARANTINE_STATUSES = frozenset({"open", "reviewing", "resolved", "dismissed"})


class QuarantineError(ValueError):
    """A quarantine or fraud operation violated its workflow contract."""


@dataclass(frozen=True, slots=True)
class FraudSignal:
    """One detected abuse signal with the stable code from docs/11."""

    signal_id: str
    code: str
    player_id: str
    device_id: str
    detail: Mapping[str, Any]
    detected_at: datetime

    def __post_init__(self) -> None:
        if self.code not in FRAUD_SIGNALS:
            raise QuarantineError("fraud_signal_unknown")


@dataclass(frozen=True, slots=True)
class QuarantineRecord:
    """Disputed value held out of the authoritative state pending review."""

    reference: str
    player_id: str
    signals: tuple[str, ...]
    disputed_value: Mapping[str, Any]
    status: str
    created_at: datetime
    resolved_at: datetime | None = None
    resolution: str = ""
    support_reference: str = ""


class InMemoryQuarantineService:
    """Quarantine disputed value and expose an audited resolution path."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, QuarantineRecord] = {}
        self._signals: list[FraudSignal] = []
        self._device_counts: dict[tuple[str, str], set[str]] = {}

    def record_signal(
        self,
        code: str,
        *,
        player_id: str,
        device_id: str,
        detail: Mapping[str, Any],
        now: datetime | None = None,
    ) -> FraudSignal:
        clock = now or datetime.now(UTC)
        signal = FraudSignal(new_uuid7(), code, player_id, device_id, dict(detail), clock)
        with self._lock:
            self._signals.append(signal)
            if code == "device_fan_out":
                key = (player_id, device_id)
                self._device_counts.setdefault(key, set())
            return signal

    def quarantine(
        self,
        *,
        player_id: str,
        signals: tuple[str, ...],
        disputed_value: Mapping[str, Any],
        now: datetime | None = None,
    ) -> QuarantineRecord:
        clock = now or datetime.now(UTC)
        if not signals or any(signal not in FRAUD_SIGNALS for signal in signals):
            raise QuarantineError("quarantine_signals_invalid")
        record = QuarantineRecord(
            f"q-{new_uuid7()}",
            player_id,
            signals,
            dict(disputed_value),
            "open",
            clock,
            support_reference=f"sup-{new_uuid7()}",
        )
        with self._lock:
            self._records[record.reference] = record
            return record

    def resolve(
        self,
        reference: str,
        *,
        resolution: str,
        now: datetime | None = None,
    ) -> QuarantineRecord:
        clock = now or datetime.now(UTC)
        if not resolution:
            raise QuarantineError("resolution_required")
        with self._lock:
            record = self._records.get(reference)
            if record is None:
                raise QuarantineError("quarantine_not_found")
            if record.status not in {"open", "reviewing"}:
                raise QuarantineError("quarantine_already_resolved")
            updated = replace(
                record,
                status="resolved",
                resolution=resolution,
                resolved_at=clock,
            )
            self._records[reference] = updated
            return updated

    def record(self, reference: str) -> QuarantineRecord:
        with self._lock:
            found = self._records.get(reference)
            if found is None:
                raise QuarantineError("quarantine_not_found")
            return found

    def records(self, player_id: str) -> tuple[QuarantineRecord, ...]:
        with self._lock:
            return tuple(item for item in self._records.values() if item.player_id == player_id)

    def signals(self) -> tuple[FraudSignal, ...]:
        with self._lock:
            return tuple(self._signals)


def detect_fraud_signals(
    *,
    action_count: int,
    window_microseconds: int,
    device_count: int,
    signature_valid: bool,
    definition_matches: bool,
    clock_shift_microseconds: int,
    repeated_rejections: int,
    seed_known: bool,
    divergence_detected: bool = False,
) -> tuple[str, ...]:
    """Pure detection of the docs/11 abuse signals."""
    detected: list[str] = []
    if window_microseconds > 0:
        rate = action_count * 60_000_000 / window_microseconds
        if rate > MAX_ACTIONS_PER_MINUTE:
            detected.append("impossible_action_rate")
    if device_count > MAX_DEVICE_FAN_OUT:
        detected.append("device_fan_out")
    if not signature_valid:
        detected.append("invalid_device_signature")
    if not definition_matches:
        detected.append("definition_mismatch")
    if clock_shift_microseconds < 0:
        detected.append("clock_rollback")
    if repeated_rejections >= 3:
        detected.append("repeated_rejected_journal")
    if not seed_known:
        detected.append("unknown_seed")
    if divergence_detected:
        detected.append("value_divergence")
    return tuple(detected)
