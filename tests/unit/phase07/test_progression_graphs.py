from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.ids import new_uuid7
from packages.domain.player_state import PlayerStateScope
from packages.domain.progression import (
    InMemoryProgressionRepository,
    NodeProgress,
    ProgressionError,
    ProgressionGraph,
    ProgressionNode,
    projection_from_events,
)

NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)
SCOPE = PlayerStateScope("studio-1", "game-1", "player-1", "profile-1")


def graph_fixture() -> ProgressionGraph:
    return ProgressionGraph.build(
        "skill_tree",
        [
            ProgressionNode("root_node", "skill_tree", entry=True),
            ProgressionNode(
                "mid_node",
                "skill_tree",
                dependencies=("root_node",),
                children=("leaf_node",),
            ),
            ProgressionNode("leaf_node", "skill_tree", dependencies=("mid_node",)),
        ],
    )


def test_graph_build_rejects_cycles_missing_refs_and_contradictions() -> None:
    with pytest.raises(ProgressionError, match="progression_reference_missing"):
        ProgressionGraph.build("ggg", [ProgressionNode("aaa", "ggg", dependencies=("ghost",))])
    with pytest.raises(ProgressionError, match="progression_cycle_detected"):
        ProgressionGraph.build(
            "ggg",
            [
                ProgressionNode("aaa", "ggg", children=("bbb",)),
                ProgressionNode("bbb", "ggg", children=("aaa",)),
            ],
        )
    with pytest.raises(ProgressionError, match="progression_exclusive_group_contradiction"):
        ProgressionGraph.build(
            "ggg",
            [
                ProgressionNode("aaa", "ggg", exclusive_group="path", required=True),
                ProgressionNode("bbb", "ggg", exclusive_group="path", required=True),
            ],
        )
    with pytest.raises(ProgressionError, match="required_progression_node_unreachable"):
        ProgressionGraph.build(
            "ggg",
            [
                ProgressionNode("aaa", "ggg", entry=True),
                ProgressionNode("bbb", "ggg", dependencies=("aaa",), children=("ccc",)),
                ProgressionNode("ccc", "ggg", dependencies=("bbb",)),
                ProgressionNode("eee", "ggg"),
                ProgressionNode("ddd", "ggg", dependencies=("eee",), required=True),
            ],
        )
    with pytest.raises(ProgressionError, match="invalid_repeat_policy"):
        ProgressionNode("xxx", "ggg", repeat_policy="forever")


def test_topological_order_is_deterministic_and_stable() -> None:
    graph = graph_fixture()
    first = graph.topological_order()
    second = graph.topological_order()
    assert first == second
    assert first.index("root_node") < first.index("mid_node") < first.index("leaf_node")


def test_unlock_enforces_dependencies_requirements_and_idempotency() -> None:
    repository = InMemoryProgressionRepository()
    graph = graph_fixture()
    with pytest.raises(ProgressionError, match="progression_requirements_not_met"):
        repository.unlock(
            SCOPE,
            graph,
            "root_node",
            idempotency_key="k1",
            logical_now=NOW,
            requirements_met=False,
            actor_id="actor",
        )
    with pytest.raises(ProgressionError, match="progression_dependencies_not_met"):
        repository.unlock(
            SCOPE,
            graph,
            "leaf_node",
            idempotency_key="k2",
            logical_now=NOW,
            requirements_met=True,
            actor_id="actor",
        )
    receipt = repository.unlock(
        SCOPE,
        graph,
        "root_node",
        idempotency_key="k1",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    assert receipt.status == "unlocked"
    replayed = repository.unlock(
        SCOPE,
        graph,
        "root_node",
        idempotency_key="k1",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    assert replayed.receipt_id == receipt.receipt_id
    with pytest.raises(ProgressionError, match="progression_node_already_unlocked"):
        repository.unlock(
            SCOPE,
            graph,
            "root_node",
            idempotency_key="k1",
            logical_now=NOW,
            requirements_met=True,
            actor_id="actor2",
        )
    repository.unlock(
        SCOPE,
        graph,
        "mid_node",
        idempotency_key="k4",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    with pytest.raises(ProgressionError, match="idempotency_conflict"):
        repository.unlock(
            SCOPE,
            graph,
            "leaf_node",
            idempotency_key="k4",
            logical_now=NOW,
            requirements_met=True,
            actor_id="actor",
        )
    with pytest.raises(ProgressionError, match="progression_node_already_unlocked"):
        repository.unlock(
            SCOPE,
            graph,
            "root_node",
            idempotency_key="k3",
            logical_now=NOW,
            requirements_met=True,
            actor_id="actor",
        )


def test_exclusive_branch_locks_siblings_permanently() -> None:
    graph = ProgressionGraph.build(
        "career",
        [
            ProgressionNode("start", "career", entry=True),
            ProgressionNode("miner", "career", dependencies=("start",), exclusive_group="class"),
            ProgressionNode("farmer", "career", dependencies=("start",), exclusive_group="class"),
        ],
    )
    repository = InMemoryProgressionRepository()
    repository.unlock(
        SCOPE,
        graph,
        "start",
        idempotency_key="s",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    repository.unlock(
        SCOPE,
        graph,
        "miner",
        idempotency_key="m",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    with pytest.raises(ProgressionError, match="progression_exclusive_branch_locked"):
        repository.unlock(
            SCOPE,
            graph,
            "farmer",
            idempotency_key="f",
            logical_now=NOW,
            requirements_met=True,
            actor_id="actor",
        )


def test_repeat_policies_allow_or_block_reunlock() -> None:
    graph = ProgressionGraph.build(
        "repeat",
        [
            ProgressionNode("once_node", "repeat", entry=True),
            ProgressionNode(
                "cooldown_node",
                "repeat",
                entry=True,
                repeat_policy="cooldown",
                repeat_cooldown_ms=1_000,
            ),
            ProgressionNode("farm_node", "repeat", entry=True, repeat_policy="repeatable"),
        ],
    )
    repository = InMemoryProgressionRepository()
    repository.unlock(
        SCOPE,
        graph,
        "once_node",
        idempotency_key="a",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    with pytest.raises(ProgressionError, match="progression_node_already_unlocked"):
        repository.unlock(
            SCOPE,
            graph,
            "once_node",
            idempotency_key="b",
            logical_now=NOW,
            requirements_met=True,
            actor_id="actor",
        )
    repository.unlock(
        SCOPE,
        graph,
        "cooldown_node",
        idempotency_key="c",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    with pytest.raises(ProgressionError, match="progression_cooldown_active"):
        repository.unlock(
            SCOPE,
            graph,
            "cooldown_node",
            idempotency_key="d",
            logical_now=NOW + timedelta(milliseconds=500),
            requirements_met=True,
            actor_id="actor",
        )
    repository.unlock(
        SCOPE,
        graph,
        "cooldown_node",
        idempotency_key="e",
        logical_now=NOW + timedelta(seconds=2),
        requirements_met=True,
        actor_id="actor",
    )
    for index in range(3):
        repository.unlock(
            SCOPE,
            graph,
            "farm_node",
            idempotency_key=f"f{index}",
            logical_now=NOW,
            requirements_met=True,
            actor_id="actor",
        )
    projection = repository.projection(SCOPE, graph)
    assert projection["nodes"]["farm_node"]["times_unlocked"] == 3
    assert projection["nodes"]["cooldown_node"]["times_unlocked"] == 2


def test_complete_requires_unlock_and_projects_status() -> None:
    graph = graph_fixture()
    repository = InMemoryProgressionRepository()
    with pytest.raises(ProgressionError, match="progression_node_not_unlocked"):
        repository.complete(
            SCOPE, graph, "root_node", idempotency_key="c1", logical_now=NOW, actor_id="actor"
        )
    repository.unlock(
        SCOPE,
        graph,
        "root_node",
        idempotency_key="u1",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    receipt = repository.complete(
        SCOPE, graph, "root_node", idempotency_key="c1", logical_now=NOW, actor_id="actor"
    )
    assert receipt.status == "completed"
    with pytest.raises(ProgressionError, match="progression_node_already_completed"):
        repository.complete(
            SCOPE, graph, "root_node", idempotency_key="c2", logical_now=NOW, actor_id="actor"
        )
    assert repository.projection(SCOPE, graph)["nodes"]["root_node"]["status"] == "completed"


def test_projection_rebuilds_from_events() -> None:
    graph = graph_fixture()
    repository = InMemoryProgressionRepository()
    repository.unlock(
        SCOPE,
        graph,
        "root_node",
        idempotency_key="u",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    events = [
        {**event, "event_id": new_uuid7(), "graph_id": graph.graph_id}
        for event in repository.events()
    ]
    rebuilt = projection_from_events(graph.graph_id, events)
    assert rebuilt["nodes"]["root_node"]["status"] == "unlocked"
    assert rebuilt["state_version"] == 1


def test_node_progress_projection_shape_is_canonical() -> None:
    record = NodeProgress("node_x", "unlocked", NOW, 2, None)
    assert record.as_dict() == {
        "node_id": "node_x",
        "status": "unlocked",
        "unlocked_at": "2026-10-20T12:00:00Z",
        "times_unlocked": 2,
        "completed_at": None,
    }
