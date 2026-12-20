from __future__ import annotations

import time
from datetime import UTC, datetime

from packages.domain.achievements import achievement_backfill
from packages.domain.modifiers import Modifier, UnlockRegistry, evaluate_modifiers
from packages.domain.player_state import PlayerStateScope
from packages.domain.progression import (
    InMemoryProgressionRepository,
    ProgressionGraph,
    ProgressionNode,
    projection_from_events,
)
from packages.domain.quests import (
    InMemoryQuestRepository,
    QuestDefinition,
    QuestObjective,
    quest_projection_from_events,
)

NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)
SCOPE = PlayerStateScope("studio-1", "game-1", "player-1", "profile-1")
DIGEST = "sha256:definition-1"


def test_bounded_performance_large_graph_build_and_projection() -> None:
    nodes = [ProgressionNode("node_000", "big_graph", entry=True)]
    for index in range(1, 2_000):
        nodes.append(
            ProgressionNode(
                f"node_{index:03d}",
                "big_graph",
                dependencies=(f"node_{index - 1:03d}",),
            )
        )
    start = time.perf_counter()
    graph = ProgressionGraph.build("big_graph", nodes)
    build_seconds = time.perf_counter() - start
    repository = InMemoryProgressionRepository()
    for index in range(2_000):
        repository.unlock(
            SCOPE,
            graph,
            f"node_{index:03d}",
            idempotency_key=f"k{index}",
            logical_now=NOW,
            requirements_met=True,
            actor_id="actor",
        )
    start = time.perf_counter()
    projection = repository.projection(SCOPE, graph)
    project_seconds = time.perf_counter() - start
    assert len(projection["nodes"]) == 2_000
    assert projection["nodes"]["node_1999"]["status"] == "unlocked"
    assert build_seconds < 5.0
    assert project_seconds < 2.0


def test_bounded_performance_quest_event_projection_rebuild() -> None:
    definition = QuestDefinition(
        "quest_grind",
        (
            QuestObjective("obj_main", counter_target=5, event_type="combat.enemy_slain.v1"),
            QuestObjective("obj_side", counter_target=5),
        ),
    )
    repository = InMemoryQuestRepository()
    repository.start(
        SCOPE,
        definition,
        idempotency_key="start",
        logical_now=NOW,
        definition_digest=DIGEST,
        requirements_met=True,
        actor_id="actor",
    )
    for index in range(5_000):
        repository.apply_event(
            SCOPE,
            {"event_id": f"e{index}", "type": "combat.enemy_slain.v1"},
            definitions={"quest_grind": definition},
            logical_now=NOW,
        )
    start = time.perf_counter()
    rebuilt = quest_projection_from_events(repository.events())
    rebuild_seconds = time.perf_counter() - start
    assert rebuilt["quest_grind"]["status"] == "active"
    assert rebuild_seconds < 5.0


def test_bounded_performance_modifier_evaluation_is_linear_bounded() -> None:
    modifiers = tuple(
        Modifier(
            f"mod_{index:04d}",
            "bonus",
            "player",
            "skill_alpha",
            index % 100,
            "stack",
            None,
            {"op": "add", "target": f"resource.pool_{index % 50}.balance", "amount": 3},
        )
        for index in range(1_000)
    )
    registry = UnlockRegistry.build({"skill_alpha": modifiers})
    base = {f"resource.pool_{index}.balance": 10 for index in range(50)}
    start = time.perf_counter()
    evaluation = evaluate_modifiers(registry, ["skill_alpha"], base, scope="graph")
    seconds = time.perf_counter() - start
    assert len(evaluation.applied) == 1_000
    assert evaluation.values["resource.pool_0.balance"] == 10 + 3 * 20
    assert seconds < 5.0


def test_bounded_performance_achievement_backfill_replay() -> None:
    from packages.domain.achievements import AchievementDefinition

    definitions = {
        f"ach_{index:03d}": AchievementDefinition(f"ach_{index:03d}", progress_target=10)
        for index in range(50)
    }
    history = [
        {
            "event_id": f"h{index}",
            "type": "achievement.progressed.v1",
            "achievement_id": f"ach_{index % 50:03d}",
            "progress": index % 11,
            "occurred_at": "2026-10-20T11:00:00Z",
        }
        for index in range(5_000)
    ]
    start = time.perf_counter()
    rebuilt = achievement_backfill(definitions, history)
    seconds = time.perf_counter() - start
    assert len(rebuilt) == 50
    assert seconds < 5.0


def test_progression_event_projector_is_bounded() -> None:
    events = [
        {
            "event_id": f"p{index}",
            "type": "progression.node_unlocked.v1",
            "graph_id": "big_graph",
            "node_id": f"node_{index % 500:03d}",
            "status": "unlocked",
            "occurred_at": "2026-10-20T11:00:00Z",
        }
        for index in range(5_000)
    ]
    start = time.perf_counter()
    rebuilt = projection_from_events("big_graph", events)
    seconds = time.perf_counter() - start
    assert rebuilt["state_version"] == 5_000
    assert seconds < 5.0
