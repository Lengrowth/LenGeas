from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.modifiers import (
    InMemoryModifierProjection,
    Modifier,
    ModifierDuration,
    ModifierError,
    UnlockRegistry,
    evaluate_modifiers,
)

NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)


def modifier_fixture(
    modifier_id: str,
    *,
    owner: str = "skill_strike",
    priority: int = 0,
    policy: str = "stack",
    target: str = "resource.gold.balance",
    op: str = "add",
    amount: int = 5,
    scope: str = "player",
    scope_id: str | None = None,
    duration: ModifierDuration | None = None,
) -> Modifier:
    value = {"op": op, "target": target, "amount": amount}
    if op == "multiply":
        value = {"op": op, "target": target, "numerator": amount, "denominator": 2}
    return Modifier(
        modifier_id,
        "bonus",
        scope,
        owner,
        priority,
        policy,
        scope_id,
        value,
        duration or ModifierDuration.always(),
    )


def test_golden_stacking_order_and_policies() -> None:
    registry = UnlockRegistry.build(
        {
            "skill_strike": (
                modifier_fixture("mod_low", owner="skill_strike", priority=1, amount=5),
                modifier_fixture("mod_high", owner="skill_strike", priority=9, amount=50),
                modifier_fixture(
                    "mod_max",
                    owner="skill_strike",
                    priority=5,
                    policy="max",
                    target="resource.iron.balance",
                    amount=7,
                ),
                modifier_fixture(
                    "mod_replace",
                    owner="skill_strike",
                    priority=3,
                    policy="replace",
                    target="resource.gem.balance",
                    amount=100,
                ),
            )
        }
    )
    evaluation = evaluate_modifiers(
        registry,
        ["skill_strike"],
        {"resource.gold.balance": 10, "resource.iron.balance": 10, "resource.gem.balance": 10},
        scope="graph",
    )
    assert evaluation.values == {
        "resource.gem.balance": 110,
        "resource.gold.balance": 65,
        "resource.iron.balance": 17,
    }
    assert [item.modifier_id for item in evaluation.applied] == [
        "mod_high",
        "mod_max",
        "mod_replace",
        "mod_low",
    ]
    assert evaluation.as_dict()["values"]["resource.gold.balance"] == 65


def test_modifier_order_is_stable_by_priority_then_id() -> None:
    registry = UnlockRegistry.build(
        {
            "a": (modifier_fixture("mod_b", owner="a", priority=5, amount=2),),
            "b": (modifier_fixture("mod_a", owner="b", priority=5, amount=3),),
            "c": (modifier_fixture("mod_c", owner="c", priority=7, amount=4),),
        }
    )
    evaluation = evaluate_modifiers(
        registry, ["a", "b", "c"], {"resource.gold.balance": 0}, scope="graph"
    )
    assert [item.modifier_id for item in evaluation.applied] == ["mod_c", "mod_a", "mod_b"]
    assert evaluation.values["resource.gold.balance"] == 9


def test_unlock_ownership_is_enforced_by_the_registry() -> None:
    with pytest.raises(ModifierError, match="modifier_ownership_conflict"):
        UnlockRegistry.build({"a": (modifier_fixture("m1", owner="b"),)})
    with pytest.raises(ModifierError, match="duplicate_modifier_registration"):
        UnlockRegistry.build(
            {
                "a": (modifier_fixture("m1", owner="a"),),
                "b": (modifier_fixture("m1", owner="b"),),
            }
        )
    registry = UnlockRegistry.build({"a": (modifier_fixture("m1", owner="a"),)})
    assert registry.owner_of("m1") == "a"
    assert registry.owner_of("missing") is None
    locked = evaluate_modifiers(registry, [], {"resource.gold.balance": 1}, scope="graph")
    assert locked.values == {"resource.gold.balance": 1}
    assert locked.applied == ()


def test_scope_and_scope_id_filtering() -> None:
    registry = UnlockRegistry.build(
        {
            "skill": (
                modifier_fixture(
                    "mod_graph", owner="skill", scope="graph", scope_id="tree_a", amount=3
                ),
                modifier_fixture("mod_player", owner="skill", scope="player", amount=4),
            )
        }
    )
    other_graph = evaluate_modifiers(
        registry,
        ["skill"],
        {"resource.gold.balance": 0},
        scope="graph",
        scope_id="tree_b",
    )
    assert other_graph.values["resource.gold.balance"] == 4
    own_graph = evaluate_modifiers(
        registry,
        ["skill"],
        {"resource.gold.balance": 0},
        scope="graph",
        scope_id="tree_a",
    )
    assert own_graph.values["resource.gold.balance"] == 7


def test_duration_hooks_expire_on_time_and_events() -> None:
    registry = UnlockRegistry.build(
        {
            "buff_time": (
                modifier_fixture(
                    "mod_until",
                    owner="buff_time",
                    duration=ModifierDuration.until_time(NOW + timedelta(hours=1)),
                ),
            ),
            "buff_event": (
                modifier_fixture(
                    "mod_event",
                    owner="buff_event",
                    duration=ModifierDuration.until_event("combat.buff_expired.v1"),
                ),
            ),
        }
    )
    active = evaluate_modifiers(
        registry,
        ["buff_time", "buff_event"],
        {"resource.gold.balance": 0},
        scope="graph",
        logical_now=NOW,
    )
    assert active.values["resource.gold.balance"] == 10
    expired = evaluate_modifiers(
        registry,
        ["buff_time", "buff_event"],
        {"resource.gold.balance": 0},
        scope="graph",
        logical_now=NOW + timedelta(hours=2),
        event_types=["combat.buff_expired.v1"],
    )
    assert expired.values["resource.gold.balance"] == 0
    with pytest.raises(ModifierError, match="modifier_duration_time_required"):
        evaluate_modifiers(
            registry,
            ["buff_time"],
            {"resource.gold.balance": 0},
            scope="graph",
        )


def test_policy_conflicts_and_multiply_operations() -> None:
    with pytest.raises(ModifierError, match="modifier_policy_conflict"):
        UnlockRegistry.build(
            {
                "a": (
                    modifier_fixture("m_stack", owner="a", policy="stack"),
                    modifier_fixture("m_max", owner="a", policy="max"),
                )
            }
        )
    registry = UnlockRegistry.build(
        {"a": (modifier_fixture("m_mul", owner="a", op="multiply", amount=3, policy="stack"),)}
    )
    doubled = evaluate_modifiers(registry, ["a"], {"resource.gold.balance": 10}, scope="graph")
    assert doubled.values["resource.gold.balance"] == 15


def test_projection_records_fired_duration_events_per_scope() -> None:
    projection = InMemoryModifierProjection()

    class Scope:
        studio_id = "studio-1"
        game_id = "game-1"
        player_id = "player-1"

    projection.record_event(Scope, "combat.buff_expired.v1")
    assert projection.event_types(Scope) == frozenset({"combat.buff_expired.v1"})
