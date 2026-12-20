"""Offline progress aggregation, caps, clock detection, and receipts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from packages.domain.saves import PLATFORM_OFFLINE_CAP_DAYS

MICROSECONDS_PER_DAY = 86_400_000_000
CAP_MICROSECONDS = PLATFORM_OFFLINE_CAP_DAYS * MICROSECONDS_PER_DAY


class OfflineProgressError(ValueError):
    """An offline evaluation violated its cap or clock contract."""


@dataclass(frozen=True, slots=True)
class OfflineResult:
    """The transparent calculation receipt returned to the client."""

    requested_microseconds: int
    credited_microseconds: int
    clock_shift_microseconds: int
    clamped: bool
    generated: Mapping[str, int]
    ticks_equivalent: int
    receipt_digest: str


ROUNDING_MODES = frozenset({"carry", "floor_per_tick"})


def evaluate_offline_progress(
    *,
    generators: dict[str, int],
    last_active_at: datetime,
    now: datetime,
    definition_cap_days: int | None = None,
    tick_microseconds: int = 1_000_000,
    rounding: str = "carry",
) -> OfflineResult:
    """Aggregate generator output equals bounded tick execution under rounding.

    `carry` accumulates fractional credit across ticks and floors once, which
    is exactly the aggregate by time decomposition. `floor_per_tick` floors
    every tick independently; a divergent total raises so the definition's
    declared rounding can never silently grant or lose value.
    """
    if tick_microseconds < 1:
        raise OfflineProgressError("tick_invalid")
    if rounding not in ROUNDING_MODES:
        raise OfflineProgressError("rounding_mode_invalid")
    elapsed = (now - last_active_at).total_seconds() * 1_000_000
    if elapsed < 0:
        shift = int(-elapsed)
        return OfflineResult(
            0,
            0,
            shift,
            False,
            {name: 0 for name in sorted(generators)},
            0,
            _digest(
                {
                    "credited": 0,
                    "shift": shift,
                    "generators": {name: 0 for name in sorted(generators)},
                }
            ),
        )
    shift = 0
    elapsed_int = int(elapsed)
    cap = CAP_MICROSECONDS
    if definition_cap_days is not None:
        if definition_cap_days < 1 or definition_cap_days > PLATFORM_OFFLINE_CAP_DAYS:
            raise OfflineProgressError("definition_cap_invalid")
        cap = definition_cap_days * MICROSECONDS_PER_DAY
    clamped = elapsed_int > cap
    credited = min(elapsed_int, cap)
    generated = {
        name: rate * credited // MICROSECONDS_PER_DAY for name, rate in sorted(generators.items())
    }
    ticks = credited // tick_microseconds
    partial = credited % tick_microseconds
    if ticks * tick_microseconds + partial != credited:
        raise OfflineProgressError("credited_decomposition_invalid")
    if rounding == "floor_per_tick":
        for name, rate in sorted(generators.items()):
            tick_sum = (
                ticks * (rate * tick_microseconds // MICROSECONDS_PER_DAY)
                + rate * partial // MICROSECONDS_PER_DAY
            )
            if tick_sum != generated[name]:
                raise OfflineProgressError("aggregate_tick_mismatch")
    return OfflineResult(
        elapsed_int,
        credited,
        shift,
        clamped,
        generated,
        ticks,
        _digest({"credited": credited, "shift": shift, "generators": generated}),
    )


def _digest(payload: dict[str, Any]) -> str:
    import hashlib
    import json

    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()
