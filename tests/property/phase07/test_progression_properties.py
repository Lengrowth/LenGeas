from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from packages.domain.modifiers import Modifier, UnlockRegistry, evaluate_modifiers
from packages.domain.player_state import PlayerStateScope
from packages.domain.progression import (
    InMemoryProgressionRepository,
    ProgressionError,
    ProgressionGraph,
    ProgressionNode,
)

NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)
SCOPE = PlayerStateScope("studio-1", "game-1", "player-1", "profile-1")

NODE_IDS = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot"]


def _acyclic_nodes(edges: list[tuple[int, int]]) -> list[ProgressionNode]:
    """Build nodes from forward edges index -> index (lower to higher, acyclic)."""
    nodes = (
        {
            name: ProgressionNode(name, "ggg", entry=(name == "alpha"))
            for name in NODE_IDS[: max(index for pair in edges for index in pair) + 1]
        }
        if edges
        else {NODE_IDS[0]: ProgressionNode(NODE_IDS[0], "ggg", entry=True)}
    )
    for source, target in edges:
        source_id = NODE_IDS[source]
        target_id = NODE_IDS[target]
        existing = nodes[source_id]
        nodes[source_id] = ProgressionNode(
            source_id,
            "ggg",
            existing.node_type,
            existing.dependencies,
            tuple(sorted(set(existing.children + (target_id,)))),
            existing.exclusive_group,
            existing.repeat_policy,
            existing.repeat_cooldown_ms,
            existing.entry,
            existing.required,
        )
        dependency = nodes[target_id]
        nodes[target_id] = ProgressionNode(
            target_id,
            "ggg",
            dependency.node_type,
            tuple(sorted(set(dependency.dependencies + (source_id,)))),
            dependency.children,
            dependency.exclusive_group,
            dependency.repeat_policy,
            dependency.repeat_cooldown_ms,
            dependency.entry,
            dependency.required,
        )
    return list(nodes.values())


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], deadline=None)
@given(
    edges=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=4),
            st.integers(min_value=1, max_value=5),
        ),
        max_size=8,
    )
)
def test_property_built_graphs_are_acyclic_and_topologically_sorted(
    edges: list[tuple[int, int]],
) -> None:
    nodes = _acyclic_nodes([(source, max(source + 1, target)) for source, target in edges])
    graph = ProgressionGraph.build("ggg", nodes)
    order = graph.topological_order()
    position = {node_id: index for index, node_id in enumerate(order)}
    for node in graph.nodes.values():
        for dependency in node.dependencies:
            assert position[dependency] < position[node.node_id]


@settings(deadline=None)
@given(
    prefix=st.lists(st.sampled_from(["unlock", "complete"]), max_size=12),
)
def test_property_completion_never_skips_unlock(prefix: list[str]) -> None:
    graph = ProgressionGraph.build("ggg", [ProgressionNode("alpha", "ggg", entry=True)])
    repository = InMemoryProgressionRepository()
    unlocked = False
    for index, operation in enumerate(prefix):
        try:
            if operation == "unlock":
                repository.unlock(
                    SCOPE,
                    graph,
                    "alpha",
                    idempotency_key=f"k{index}",
                    logical_now=NOW,
                    requirements_met=True,
                    actor_id="actor",
                )
                unlocked = True
            else:
                repository.complete(
                    SCOPE,
                    graph,
                    "alpha",
                    idempotency_key=f"k{index}",
                    logical_now=NOW,
                    actor_id="actor",
                )
                assert unlocked
        except ProgressionError:
            pass
    status = repository.projection(SCOPE, graph)["nodes"]["alpha"]["status"]
    assert status in {"locked", "unlocked", "completed"}
    if status == "completed":
        assert unlocked


@settings(deadline=None)
@given(
    amounts=st.lists(st.integers(min_value=1, max_value=50), min_size=1, max_size=10),
    unlock_count=st.integers(min_value=0, max_value=5),
)
def test_property_modifier_evaluation_is_deterministic_and_bounded(
    amounts: list[int], unlock_count: int
) -> None:
    modifiers = tuple(
        Modifier(
            f"mod_{index:02d}",
            "bonus",
            "player",
            "skill",
            index,
            "stack",
            None,
            {"op": "add", "target": "resource.gold.balance", "amount": amount},
        )
        for index, amount in enumerate(amounts)
    )
    registry = UnlockRegistry.build({"skill": modifiers})
    unlocked = ["skill"] if unlock_count else []
    first = evaluate_modifiers(registry, unlocked, {"resource.gold.balance": 0}, scope="graph")
    second = evaluate_modifiers(registry, unlocked, {"resource.gold.balance": 0}, scope="graph")
    assert first.values == second.values
    assert first.applied == second.applied
    expected = sum(amounts) if unlock_count else 0
    assert first.values["resource.gold.balance"] == expected


@settings(deadline=None)
@given(
    delays=st.lists(st.integers(min_value=0, max_value=5_000), min_size=0, max_size=10),
)
def test_property_quest_counters_never_exceed_targets(delays: list[int]) -> None:
    from packages.domain.quests import InMemoryQuestRepository, QuestDefinition, QuestObjective

    definition = QuestDefinition(
        "quest_repeat",
        (QuestObjective("obj_main", counter_target=2, event_type="combat.enemy_slain.v1"),),
    )
    repository = InMemoryQuestRepository()
    repository.start(
        SCOPE,
        definition,
        idempotency_key="start",
        logical_now=NOW,
        definition_digest="sha256:d",
        requirements_met=True,
        actor_id="actor",
    )
    for index, delay in enumerate(delays):
        repository.apply_event(
            SCOPE,
            {"event_id": f"event-{index}", "type": "combat.enemy_slain.v1"},
            definitions={"quest_repeat": definition},
            logical_now=NOW + timedelta(milliseconds=delay),
        )
    projection = repository.projection(SCOPE)["quest_repeat"]
    assert projection["progress"]["obj_main"] <= 2
    if projection["progress"]["obj_main"] == 2:
        assert projection["status"] == "completed"
    else:
        assert projection["status"] == "active"
