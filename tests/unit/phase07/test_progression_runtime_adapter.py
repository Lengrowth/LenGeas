from __future__ import annotations

import pytest

from packages.domain.progression import ProgressionError
from packages.domain.progression_runtime import (
    commands_from_effects,
    progression_reward_from_runtime_plan,
)
from packages.runtime.src.lengeas_runtime.actions import ActionPlan, PlannedOperation
from packages.runtime.src.lengeas_runtime.conditions import Explanation


def plan_with_effects(effects: tuple[PlannedOperation, ...], *, allowed: bool = True) -> ActionPlan:
    return ActionPlan(
        "quest_complete",
        "sha256:input",
        allowed,
        Explanation("condition", allowed, "passed"),
        (),
        effects,
        (),
        (),
        (),
        len(effects),
    )


def test_trusted_unlock_and_objective_effects_become_domain_commands() -> None:
    plan = plan_with_effects(
        (
            PlannedOperation("unlock", "core", "progression.skill_strike.unlocked", None, 0),
            PlannedOperation("complete_objective", "core", "quest.quest_intro.slay_three", None, 1),
        )
    )
    commands = commands_from_effects(plan)
    assert commands.unlocks == ("skill_strike",)
    assert commands.objective_completions == (("quest_intro", "slay_three"),)


def test_direct_progression_state_writes_are_rejected() -> None:
    with pytest.raises(ProgressionError, match="runtime_action_denied"):
        commands_from_effects(plan_with_effects((), allowed=False))
    with pytest.raises(
        ProgressionError, match="runtime_progression_effect_must_use_domain_handler"
    ):
        commands_from_effects(
            plan_with_effects(
                (PlannedOperation("set", "core", "progression.skill_strike.status", "unlocked", 0),)
            )
        )
    with pytest.raises(
        ProgressionError, match="runtime_progression_effect_must_use_domain_handler"
    ):
        commands_from_effects(
            plan_with_effects(
                (PlannedOperation("increment", "core", "quest.quest_intro.slay_three", 1, 0),)
            )
        )
    with pytest.raises(ProgressionError, match="runtime_duplicate_unlock_target"):
        commands_from_effects(
            plan_with_effects(
                (
                    PlannedOperation(
                        "unlock", "core", "progression.skill_strike.unlocked", None, 0
                    ),
                    PlannedOperation(
                        "unlock", "core", "progression.skill_strike.unlocked", None, 1
                    ),
                )
            )
        )
    with pytest.raises(ProgressionError, match="runtime_objective_target_invalid"):
        commands_from_effects(
            plan_with_effects(
                (PlannedOperation("complete_objective", "core", "quest.quest_intro", None, 0),)
            )
        )


def test_unlock_rewards_expand_through_domain_handlers_only() -> None:
    reward_plan = ActionPlan(
        "grant",
        "sha256:input",
        True,
        Explanation("condition", True, "passed"),
        (),
        (),
        (
            PlannedOperation(
                "grant_unlock",
                "core",
                None,
                {"target": {"kind": "progression", "id": "skill_smith", "graph_id": "skill_tree"}},
                0,
            ),
        ),
        (),
        (),
        1,
    )
    rewards = progression_reward_from_runtime_plan(reward_plan)
    assert rewards["entries"] == (
        {"kind": "unlock", "graph_id": "skill_tree", "node_id": "skill_smith"},
    )
    denied = ActionPlan(
        "grant",
        "d",
        False,
        Explanation("condition", False, "denied"),
        (),
        (),
        (),
        (),
        (),
        0,
    )
    with pytest.raises(ProgressionError, match="runtime_action_denied"):
        progression_reward_from_runtime_plan(denied)
    resource_reward = ActionPlan(
        "grant",
        "d",
        True,
        Explanation("condition", True, "passed"),
        (),
        (),
        (PlannedOperation("grant_resource", "core", None, {"target": {"kind": "resource"}}, 0),),
        (),
        (),
        1,
    )
    with pytest.raises(ProgressionError, match="runtime_reward_requires_domain_handler"):
        progression_reward_from_runtime_plan(resource_reward)
