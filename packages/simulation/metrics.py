"""Deterministic synthetic player simulation and metric aggregation."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Any

from packages.domain.simulation_spec import REQUIRED_METRICS, SimulationSpec, SyntheticProfile
from packages.runtime.src.lengeas_runtime.rng import PCG64
from packages.runtime.src.lengeas_runtime.serialization import canonical_bytes
from packages.simulation.strategies import (
    MAX_ACTIONS_PER_SESSION,
    VisibleState,
    choose_action,
    unlock_cost,
    upgrade_cost,
)

MILESTONES = ("first_upgrade", "first_unlock", "first_content_node", "first_prestige")
_PRECISION = Decimal("0.000001")


class SimulationRunnerError(ValueError):
    """The runner violated a pinned specification, checkpoint, or metric contract."""


def decimal_text(value: Decimal) -> str:
    """Normalized fixed decimal text: floats never enter canonical bytes."""
    if value == 0:
        return "0"
    rounded = value.quantize(_PRECISION, rounding=ROUND_HALF_EVEN).normalize()
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"-0", ""} else text


def _q(value: Decimal) -> str:
    return decimal_text(value)


def _dec(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(1 if value else 0)
    return Decimal(str(value))


@dataclass(frozen=True, slots=True)
class ModelBehavior:
    """Optional seeded-defect knobs used by the Phase 11 corpus.

    Normal runs use the neutral defaults. Defect scenarios change one knob so
    assertions can prove they catch each seeded defect deterministically.
    """

    progression_speed: int = 1
    progression_divisor: int = 1
    profitable_loop: bool = False
    impossible_node: bool = False
    ad_pressure: int = 1
    weak_sink: bool = False
    overflow: bool = False
    purchase_duplication: bool = False
    exchange_cycle: bool = False
    claim_loop: bool = False
    offline_abuse: bool = False

    def __post_init__(self) -> None:
        if self.progression_speed < 1 or self.progression_divisor < 1:
            raise SimulationRunnerError("behavior_progression_invalid")
        if self.ad_pressure < 1 or self.ad_pressure > 100:
            raise SimulationRunnerError("behavior_ad_pressure_invalid")

    @property
    def digest(self) -> str:
        return hashlib.sha256(
            canonical_bytes(
                {
                    "progression_speed": self.progression_speed,
                    "progression_divisor": self.progression_divisor,
                    "profitable_loop": self.profitable_loop,
                    "impossible_node": self.impossible_node,
                    "ad_pressure": self.ad_pressure,
                    "weak_sink": self.weak_sink,
                    "overflow": self.overflow,
                    "purchase_duplication": self.purchase_duplication,
                    "exchange_cycle": self.exchange_cycle,
                    "claim_loop": self.claim_loop,
                    "offline_abuse": self.offline_abuse,
                }
            )
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class SampleOutcome:
    """One deterministic synthetic player trajectory."""

    key: str
    profile_kind: str
    profile_index: int
    member: int
    seed_index: int
    seed: int
    digest: str
    metrics: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "profile_kind": self.profile_kind,
            "profile_index": self.profile_index,
            "member": self.member,
            "seed_index": self.seed_index,
            "seed": self.seed,
            "digest": self.digest,
            "metrics": dict(self.metrics),
        }


def sample_key(profile_index: int, member: int, seed_index: int) -> str:
    return f"{profile_index}:{member}:{seed_index}"


def _chance(rng: PCG64, probability: float) -> bool:
    if probability <= 0.0:
        return False
    if probability >= 1.0:
        return True
    return rng.randbelow(10_000) < int(probability * 10_000)


def _session_hours(profile: SyntheticProfile, spec: SimulationSpec) -> list[int]:
    days = max(1, min(spec.schedule.days, (spec.simulated_hours + 23) // 24))
    hours = sorted(spec.schedule.active_hours)
    scheduled: list[int] = []
    for day in range(days):
        for slot in range(profile.sessions_per_day):
            hour = hours[(slot + day) % len(hours)]
            absolute = day * 24 + hour
            if absolute < spec.simulated_hours:
                scheduled.append(absolute)
    if not scheduled:
        scheduled.append(0)
    return scheduled


def simulate_sample(
    spec: SimulationSpec,
    profile_index: int,
    member: int,
    seed_index: int,
    seed: int,
    *,
    behavior: ModelBehavior | None = None,
) -> SampleOutcome:
    """Run one synthetic player using the pure runtime PCG64 and visible state."""
    profile = spec.profiles[profile_index]
    model = behavior or ModelBehavior()
    rng = PCG64.from_seed(seed)
    coins = 0
    upgrade_level = 0
    content_nodes = 0
    prestige_count = 0
    faucet = 0
    sink = 0
    action_denials = 0
    overflow_count = 0
    timer_backlog = 0
    ad_opportunities = 0
    ads_watched = 0
    offer_exposure = 0
    purchase_values: list[int] = []
    paywall_detection = 0
    actions_count = 0
    events_count = 0
    effects_count = 0
    quests_completed = 0
    achievements_unlocked = 0
    upgrade_attempts = 0
    upgrade_successes = 0
    wait_time = Decimal(0)
    dead_end = 0
    difficulty_wall = 0
    first_action: Decimal | None = None
    first_upgrade: Decimal | None = None
    first_unlock: Decimal | None = None
    first_content_node: Decimal | None = None
    first_prestige: Decimal | None = None
    quest_times: list[Decimal] = []
    achievement_times: list[Decimal] = []
    session_durations: list[Decimal] = []
    return_gaps: list[Decimal] = []
    state_size_max = 0
    previous_session_end: Decimal | None = None
    sessions = _session_hours(profile, spec)
    session_index = 0

    for start_hour in sessions:
        start = Decimal(start_hour)
        if previous_session_end is not None:
            gap = start - previous_session_end
            if gap > 0:
                return_gaps.append(gap)
        session_index += 1
        action_limit = MAX_ACTIONS_PER_SESSION
        raw_actions = (
            profile.session_length_minutes * 60 // profile.action_gap_seconds
            if profile.action_gap_seconds > 0
            else MAX_ACTIONS_PER_SESSION
        )
        action_limit = min(MAX_ACTIONS_PER_SESSION, max(1, raw_actions))
        if _chance(rng, spec.network.disconnect_probability_per_session):
            remaining = action_limit // 2
            timer_backlog += action_limit - remaining
            action_limit = max(1, remaining)
        if _chance(rng, profile.offline_probability):
            offline_hours = Decimal(1 + rng.randbelow(8))
            if model.offline_abuse:
                bonus = int(offline_hours) * 1000
                faucet += bonus
                coins += bonus
            else:
                bonus = int(offline_hours) * max(1, 2 + upgrade_level)
                faucet += bonus
                coins += bonus
            return_gaps.append(offline_hours)
        wait_time += Decimal(spec.network.latency_ms_p95) / Decimal(3_600_000)
        session_actions = 0
        for action_offset in range(action_limit):
            elapsed_minutes = Decimal(action_offset * max(1, profile.action_gap_seconds)) / Decimal(
                60
            )
            now = start + elapsed_minutes / Decimal(60)
            if first_action is None:
                first_action = now
            session_actions += 1
            visible = VisibleState(
                coins=coins,
                upgrade_level=upgrade_level,
                content_nodes=content_nodes,
                prestige_count=prestige_count,
                session_index=session_index,
                action_index=actions_count,
                quests_completed=quests_completed,
                achievements_unlocked=achievements_unlocked,
                ads_watched=ads_watched,
                offers_seen=offer_exposure,
                purchases=len(purchase_values),
                paywall_blocked=paywall_detection > 0,
            )
            action = choose_action(profile, visible, rng)
            actions_count += 1
            events_count += 1
            if action == "play":
                income = max(
                    1,
                    (5 + upgrade_level * 2) * model.progression_speed // model.progression_divisor,
                )
                if model.profitable_loop or model.exchange_cycle:
                    income += 60
                faucet += income
                coins += income
                if actions_count % 5 == 0:
                    quests_completed += 1
                    quest_times.append(now)
                    events_count += 1
            elif action == "upgrade":
                upgrade_attempts += 1
                cost = upgrade_cost(upgrade_level)
                if model.weak_sink:
                    cost = max(1, cost // 4)
                if coins >= cost:
                    coins -= cost
                    sink += cost
                    upgrade_level += 1
                    upgrade_successes += 1
                    effects_count += 1
                    if first_upgrade is None:
                        first_upgrade = now
                        achievements_unlocked += 1
                        achievement_times.append(now)
                else:
                    action_denials += 1
                    wait_time += Decimal(1) / Decimal(4)
                    if cost > max(1, coins) * 3:
                        difficulty_wall += 1
            elif action == "unlock":
                if model.impossible_node:
                    action_denials += 1
                    dead_end += 1
                    difficulty_wall += 1
                else:
                    cost = unlock_cost(content_nodes)
                    if model.weak_sink:
                        cost = max(1, cost // 4)
                    if coins >= cost:
                        coins -= cost
                        sink += cost
                        content_nodes += 1
                        effects_count += 1
                        if first_unlock is None:
                            first_unlock = now
                            achievements_unlocked += 1
                            achievement_times.append(now)
                        if content_nodes >= 2 and first_content_node is None:
                            first_content_node = now
                    else:
                        action_denials += 1
                        wait_time += Decimal(1) / Decimal(4)
                        if cost > max(1, coins) * 3:
                            difficulty_wall += 1
            elif action == "prestige":
                if upgrade_level >= 5:
                    prestige_count += 1
                    if first_prestige is None:
                        first_prestige = now
                        achievements_unlocked += 1
                        achievement_times.append(now)
                    retained = coins * 10 // 100
                    sink += coins - retained
                    coins = retained
                    upgrade_level = 0
                    content_nodes = 0
                    effects_count += 1
                else:
                    action_denials += 1
                    dead_end += 1
            elif action == "watch_ad":
                for _ in range(model.ad_pressure):
                    ad_opportunities += 1
                    if _chance(rng, spec.ad.impression_probability) or profile.kind == (
                        "rewarded_ad"
                    ):
                        reward = 5
                        faucet += reward
                        coins += reward
                        ads_watched += 1
                        effects_count += 1
            elif action == "purchase":
                offer_exposure += 1
                probability = min(
                    1.0,
                    profile.spend_probability * spec.payment.purchase_probability_multiplier,
                )
                if _chance(rng, probability):
                    value = 499
                    if model.purchase_duplication:
                        value *= 2
                    purchase_values.append(value)
                    grant = 100 * (2 if model.purchase_duplication else 1)
                    faucet += grant
                    coins += grant
                    effects_count += 1
                    if _chance(rng, spec.payment.refund_probability):
                        pass
                else:
                    paywall_detection += 1
            elif action == "claim_offer":
                offer_exposure += 1
                if model.claim_loop:
                    grant = 25
                    faucet += grant
                    coins += grant
                    effects_count += 1
                elif _chance(rng, max(spec.ad.click_probability, 0.25)):
                    grant = 15
                    faucet += grant
                    coins += grant
                    effects_count += 1
            if model.overflow and coins > 500:
                overflow_count += 1
                excess = coins - 500
                sink += excess
                coins = 500
            state_size = (
                256
                + upgrade_level * 32
                + content_nodes * 64
                + len(purchase_values) * 48
                + prestige_count * 16
                + quests_completed * 8
                + achievements_unlocked * 8
            )
            if state_size > state_size_max:
                state_size_max = state_size
        duration_minutes = Decimal(session_actions * max(1, profile.action_gap_seconds)) / Decimal(
            60
        )
        session_durations.append(duration_minutes)
        previous_session_end = start + duration_minutes / Decimal(60)

    hours = Decimal(spec.simulated_hours)
    inflation = Decimal(faucet) / Decimal(sink) if sink > 0 else Decimal(faucet)
    affordability = Decimal(upgrade_successes) / Decimal(max(1, upgrade_attempts))
    quest_pacing = (
        sum(
            (quest_times[index] - quest_times[index - 1] for index in range(1, len(quest_times))),
            Decimal(0),
        )
        / Decimal(max(1, len(quest_times) - 1))
        if len(quest_times) > 1
        else Decimal(0)
    )
    achievement_pacing = (
        sum(
            (
                achievement_times[index] - achievement_times[index - 1]
                for index in range(1, len(achievement_times))
            ),
            Decimal(0),
        )
        / Decimal(max(1, len(achievement_times) - 1))
        if len(achievement_times) > 1
        else Decimal(0)
    )
    average_session_duration = (
        sum(session_durations, Decimal(0)) / Decimal(len(session_durations))
        if session_durations
        else Decimal(0)
    )
    average_return_gap = (
        sum(return_gaps, Decimal(0)) / Decimal(len(return_gaps)) if return_gaps else Decimal(0)
    )
    final_state_size = (
        256
        + upgrade_level * 32
        + content_nodes * 64
        + len(purchase_values) * 48
        + prestige_count * 16
        + quests_completed * 8
        + achievements_unlocked * 8
    )
    persisted_bytes = max(state_size_max, final_state_size)
    cpu_microseconds = actions_count * 40 + events_count * 10 + effects_count * 15
    metrics: dict[str, Any] = {
        "time_to_first_action": _q(first_action) if first_action is not None else None,
        "time_to_first_upgrade": _q(first_upgrade) if first_upgrade is not None else None,
        "time_to_first_unlock": _q(first_unlock) if first_unlock is not None else None,
        "time_to_first_content_node": (
            _q(first_content_node) if first_content_node is not None else None
        ),
        "time_to_session_end": _q(average_session_duration),
        "time_to_first_prestige": _q(first_prestige) if first_prestige is not None else None,
        "milestone_completion_rate": {
            milestone: int(value is not None)
            for milestone, value in (
                ("first_upgrade", first_upgrade),
                ("first_unlock", first_unlock),
                ("first_content_node", first_content_node),
                ("first_prestige", first_prestige),
            )
        },
        "milestone_percentiles": {
            "first_upgrade": _q(first_upgrade) if first_upgrade is not None else None,
            "first_unlock": _q(first_unlock) if first_unlock is not None else None,
            "first_content_node": (
                _q(first_content_node) if first_content_node is not None else None
            ),
            "first_prestige": _q(first_prestige) if first_prestige is not None else None,
        },
        "resource_faucet": faucet,
        "resource_sink": sink,
        "resource_balance": coins,
        "inflation": _q(inflation),
        "stranded_value": coins,
        "affordability": _q(affordability),
        "wait_time": _q(wait_time),
        "dead_end": dead_end,
        "difficulty_wall": difficulty_wall,
        "quest_pacing": _q(quest_pacing),
        "achievement_pacing": _q(achievement_pacing),
        "session_count": len(session_durations),
        "session_duration": _q(average_session_duration),
        "return_timing": _q(average_return_gap),
        "ad_opportunities": ad_opportunities,
        "offer_exposure": offer_exposure,
        "purchase_value_distribution": purchase_values,
        "paywall_detection": paywall_detection,
        "action_denial": action_denials,
        "overflow": overflow_count,
        "timer_backlog": timer_backlog,
        "state_size_growth": persisted_bytes,
        "cpu_time_per_simulated_hour": _q(Decimal(cpu_microseconds) / Decimal(1_000_000) / hours),
        "memory_per_simulated_hour": _q(Decimal(persisted_bytes) / hours),
        "events_per_simulated_hour": _q(Decimal(events_count) / hours),
        "effects_per_simulated_hour": _q(Decimal(effects_count) / hours),
        "persisted_bytes_per_simulated_hour": _q(Decimal(persisted_bytes) / hours),
    }
    digest = hashlib.sha256(
        canonical_bytes(
            {
                "key": sample_key(profile_index, member, seed_index),
                "profile_kind": profile.kind,
                "seed": seed,
                "behavior": model.digest,
                "metrics": metrics,
            }
        )
    ).hexdigest()
    return SampleOutcome(
        sample_key(profile_index, member, seed_index),
        profile.kind,
        profile_index,
        member,
        seed_index,
        seed,
        digest,
        metrics,
    )


def _percentile(sorted_values: Sequence[Decimal], fraction: Decimal) -> Decimal:
    if not sorted_values:
        return Decimal(0)
    position = Decimal(len(sorted_values) - 1) * fraction
    lower = int(position)
    upper = min(len(sorted_values) - 1, lower + 1)
    weight = position - Decimal(lower)
    return sorted_values[lower] * (Decimal(1) - weight) + sorted_values[upper] * weight


def summarize(values: Sequence[Decimal]) -> dict[str, Any]:
    if not values:
        return {
            "count": 0,
            "mean": "0",
            "p50": "0",
            "p90": "0",
            "p95": "0",
            "p99": "0",
            "min": "0",
            "max": "0",
            "sum": "0",
            "stddev": "0",
        }
    ordered = sorted(values)
    with localcontext() as context:
        context.prec = 28
        count = Decimal(len(ordered))
        total = sum(ordered, Decimal(0))
        mean = total / count
        variance = sum(((value - mean) ** 2 for value in ordered), Decimal(0)) / count
        stddev = variance.sqrt()
    return {
        "count": len(ordered),
        "mean": _q(mean),
        "p50": _q(_percentile(ordered, Decimal("0.50"))),
        "p90": _q(_percentile(ordered, Decimal("0.90"))),
        "p95": _q(_percentile(ordered, Decimal("0.95"))),
        "p99": _q(_percentile(ordered, Decimal("0.99"))),
        "min": _q(ordered[0]),
        "max": _q(ordered[-1]),
        "sum": _q(total),
        "stddev": _q(stddev),
    }


def _collect_scalar(outcomes: Sequence[SampleOutcome], metric: str) -> list[Decimal]:
    values: list[Decimal] = []
    for outcome in outcomes:
        raw = outcome.metrics.get(metric)
        if raw is None:
            continue
        if metric == "purchase_value_distribution":
            if isinstance(raw, list):
                values.extend(_dec(item) for item in raw)
            continue
        if isinstance(raw, (str, int, Decimal)):
            values.append(_dec(raw))
    return values


def _aggregate_group(outcomes: Sequence[SampleOutcome], metrics: Sequence[str]) -> dict[str, Any]:
    section: dict[str, Any] = {"sample_count": len(outcomes)}
    for metric in metrics:
        if metric == "milestone_completion_rate":
            milestone_rates: dict[str, Any] = {}
            for milestone in MILESTONES:
                values = [
                    _dec(outcome.metrics[metric][milestone])
                    for outcome in outcomes
                    if isinstance(outcome.metrics.get(metric), Mapping)
                ]
                rate = sum(values, Decimal(0)) / Decimal(len(values)) if values else Decimal(0)
                milestone_rates[milestone] = {"rate": _q(rate), "count": len(values)}
            section[metric] = milestone_rates
        elif metric == "milestone_percentiles":
            by_milestone: dict[str, Any] = {}
            for milestone in MILESTONES:
                values = []
                for outcome in outcomes:
                    raw = outcome.metrics.get(metric)
                    if isinstance(raw, Mapping):
                        item = raw.get(milestone)
                        if item is not None:
                            values.append(_dec(item))
                by_milestone[milestone] = summarize(values)
            section[metric] = by_milestone
        else:
            section[metric] = summarize(_collect_scalar(outcomes, metric))
    return section


def aggregate_samples(
    outcomes: Sequence[SampleOutcome],
    spec: SimulationSpec,
) -> dict[str, Any]:
    """Build deterministic per-cohort and overall metric summaries."""
    if not outcomes:
        raise SimulationRunnerError("simulation_no_samples")
    metrics = [metric for metric in REQUIRED_METRICS if metric in spec.metrics]
    by_kind: dict[str, list[SampleOutcome]] = {}
    for outcome in outcomes:
        by_kind.setdefault(outcome.profile_kind, []).append(outcome)
    return {
        "sample_count": len(outcomes),
        "metrics": metrics,
        "overall": _aggregate_group(outcomes, metrics),
        "cohorts": {kind: _aggregate_group(by_kind[kind], metrics) for kind in sorted(by_kind)},
        "profile_kinds": sorted(by_kind),
    }


def metric_numeric(
    aggregate: Mapping[str, Any],
    metric: str,
    *,
    cohort: str = "overall",
    percentile: str = "mean",
    dimension: str | None = None,
) -> Decimal | None:
    """Resolve one assertion-readable numeric value from an aggregate."""
    if cohort == "overall":
        raw_overall = aggregate.get("overall", {})
        if not isinstance(raw_overall, Mapping):
            return None
        section: Mapping[str, Any] = raw_overall
    else:
        cohorts = aggregate.get("cohorts", {})
        if not isinstance(cohorts, Mapping) or cohort not in cohorts:
            return None
        section = cohorts[cohort]
    value = section.get(metric) if isinstance(section, Mapping) else None
    if value is None:
        return None
    if dimension is not None:
        if isinstance(value, Mapping) and dimension in value:
            value = value[dimension]
        else:
            return None
    if isinstance(value, Mapping):
        if percentile in value:
            raw = value[percentile]
        elif "rate" in value:
            raw = value["rate"]
        else:
            return None
        if raw is None or isinstance(raw, Mapping):
            return None
        return _dec(raw)
    if isinstance(value, (int, str, Decimal)) and not isinstance(value, bool):
        return _dec(value)
    return None


def sampled_trace(
    outcomes: Sequence[SampleOutcome], *, limit: int = 24
) -> tuple[dict[str, Any], ...]:
    """A deterministic bounded trace sample (first and last outcomes)."""
    if len(outcomes) <= limit:
        selected = list(outcomes)
    else:
        half = limit // 2
        selected = list(outcomes[:half]) + list(outcomes[-half:])
    return tuple(
        {
            "key": outcome.key,
            "profile_kind": outcome.profile_kind,
            "seed": outcome.seed,
            "digest": outcome.digest,
            "metrics": {
                key: outcome.metrics[key]
                for key in sorted(outcome.metrics)
                if key
                in {
                    "time_to_first_action",
                    "time_to_first_upgrade",
                    "resource_balance",
                    "resource_faucet",
                    "resource_sink",
                    "session_count",
                    "purchase_value_distribution",
                }
            },
        }
        for outcome in selected
    )
