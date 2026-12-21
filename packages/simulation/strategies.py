"""Deterministic synthetic player strategies over visible state only.

Strategies receive only the visible player state and a seeded PCG64
generator. They never inspect hidden future rewards, definition internals,
or wall-clock time. The eleven profile kinds mirror the documented v1
synthetic profile catalog in `packages.domain.simulation_spec`.
"""

from __future__ import annotations

from dataclasses import dataclass

from packages.domain.simulation_spec import SyntheticProfile
from packages.runtime.src.lengeas_runtime.rng import PCG64

ACTIONS = (
    "play",
    "upgrade",
    "unlock",
    "prestige",
    "watch_ad",
    "purchase",
    "claim_offer",
)
MAX_ACTIONS_PER_SESSION = 24


def upgrade_cost(level: int) -> int:
    """Visible upgrade price curve: integer-only and monotonic."""
    return 10 * (level + 1) * (level + 1)


def unlock_cost(content_nodes: int) -> int:
    """Visible content-node unlock price curve."""
    return 40 * (content_nodes + 1) * (content_nodes + 1)


@dataclass(frozen=True, slots=True)
class VisibleState:
    """The only state a strategy may read when selecting the next action."""

    coins: int
    upgrade_level: int
    content_nodes: int
    prestige_count: int
    session_index: int
    action_index: int
    quests_completed: int
    achievements_unlocked: int
    ads_watched: int
    offers_seen: int
    purchases: int
    paywall_blocked: bool = False

    @property
    def next_upgrade_cost(self) -> int:
        return upgrade_cost(self.upgrade_level)

    @property
    def next_unlock_cost(self) -> int:
        return unlock_cost(self.content_nodes)


def _chance(rng: PCG64, probability: float) -> bool:
    if probability <= 0.0:
        return False
    if probability >= 1.0:
        return True
    threshold = int(probability * 10_000)
    return rng.randbelow(10_000) < threshold


def choose_action(
    profile: SyntheticProfile,
    visible: VisibleState,
    rng: PCG64,
) -> str:
    """Select one action from visible state and the profile's declared goal."""
    kind = profile.kind
    if kind == "casual":
        if visible.coins >= visible.next_upgrade_cost and visible.action_index % 3 == 0:
            return "upgrade"
        return "play"
    if kind == "regular":
        if visible.coins >= visible.next_upgrade_cost:
            return "upgrade"
        return "play"
    if kind == "heavy":
        if visible.coins >= visible.next_unlock_cost and visible.content_nodes < 6:
            return "unlock"
        if visible.coins >= visible.next_upgrade_cost:
            return "upgrade"
        if visible.upgrade_level >= 8:
            return "prestige"
        return "play"
    if kind == "no_spend":
        if visible.coins >= visible.next_upgrade_cost:
            return "upgrade"
        if visible.coins >= visible.next_unlock_cost:
            return "unlock"
        return "play"
    if kind == "rewarded_ad":
        if _chance(rng, profile.rewarded_ad_probability):
            return "watch_ad"
        if visible.coins >= visible.next_upgrade_cost:
            return "upgrade"
        return "play"
    if kind == "purchaser":
        if _chance(rng, profile.spend_probability):
            return "purchase" if visible.offers_seen % 2 == 0 else "claim_offer"
        if visible.coins >= visible.next_upgrade_cost:
            return "upgrade"
        return "play"
    if kind == "completionist":
        if visible.coins >= visible.next_unlock_cost:
            return "unlock"
        if visible.coins >= visible.next_upgrade_cost:
            return "upgrade"
        return "play"
    if kind == "optimizer":
        if visible.coins >= visible.next_unlock_cost and visible.content_nodes < 4:
            return "unlock"
        if visible.coins >= visible.next_upgrade_cost:
            return "upgrade"
        return "play"
    if kind == "churn_risk":
        if _chance(rng, 0.15):
            return "watch_ad"
        return "play"
    if kind == "offline_heavy":
        if visible.coins >= visible.next_upgrade_cost and _chance(rng, 0.5):
            return "upgrade"
        return "play"
    if kind == "adversarial":
        roll = rng.randbelow(100)
        if roll < 30:
            return "claim_offer"
        if roll < 50:
            return "purchase"
        if roll < 70:
            return "watch_ad"
        if roll < 85 and visible.coins >= visible.next_upgrade_cost:
            return "upgrade"
        return "play"
    return "play"
