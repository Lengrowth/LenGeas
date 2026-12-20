from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.progression_api import create_progression_router
from packages.domain.achievements import (
    AchievementDefinition,
    InMemoryAchievementRepository,
)
from packages.domain.authorization.policy import Actor, ActorKind
from packages.domain.progression import (
    InMemoryProgressionRepository,
    ProgressionGraph,
    ProgressionNode,
)
from packages.domain.quests import (
    InMemoryQuestRepository,
    QuestDefinition,
    QuestObjective,
)
from packages.domain.tenancy.models import Environment, MembershipRole

NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)
DIGEST = "sha256:definition-1"


def build_app() -> FastAPI:
    actor = Actor(
        "actor-1",
        ActorKind.ACCOUNT,
        "studio-1",
        roles=frozenset({MembershipRole.DEVELOPER}),
        game_ids=frozenset({"game-1"}),
        environments=frozenset({Environment.TESTING}),
    )
    graph = ProgressionGraph.build(
        "skill_tree",
        [
            ProgressionNode("root_node", "skill_tree", entry=True),
            ProgressionNode("mid_node", "skill_tree", dependencies=("root_node",)),
            ProgressionNode("leaf_node", "skill_tree", dependencies=("mid_node",)),
        ],
    )
    quests = {
        "quest_intro": QuestDefinition(
            "quest_intro",
            (QuestObjective("obj_main", counter_target=1),),
            ({"kind": "resource"},),
        )
    }
    achievements = {
        "slay_100": AchievementDefinition("slay_100", progress_target=2),
        "secret_room": AchievementDefinition("secret_room", hidden=True),
    }

    async def trusted_identity() -> tuple[Actor, Environment]:
        return actor, Environment.TESTING

    async def graph_provider(graph_id: str) -> ProgressionGraph:
        return graph

    async def quest_provider() -> Any:
        return quests

    async def achievement_provider() -> Any:
        return achievements

    async def requirement_evaluator(graph_id: str, node_id: str, player_id: str) -> bool:
        return True

    async def digest_provider() -> str:
        return DIGEST

    granted: list[dict[str, Any]] = []

    async def reward_granter(payload: Any) -> Any:
        granted.append(dict(payload))
        return {"granted": True}

    app = FastAPI()
    app.include_router(
        create_progression_router(
            InMemoryProgressionRepository(),
            InMemoryQuestRepository(),
            InMemoryAchievementRepository(),
            trusted_identity,
            graph_provider,
            quest_provider,
            achievement_provider,
            requirement_evaluator,
            digest_provider,
            reward_granter=reward_granter,
            logical_clock=lambda: NOW,
        )
    )
    app.state.granted = granted
    return app


def test_full_progression_quest_achievement_flow_is_auditable() -> None:
    app = build_app()
    client = TestClient(app)
    root = "/api/v1/games/game-1/players/player-1"
    for node, key in (("root_node", "u1"), ("mid_node", "u2"), ("leaf_node", "u3")):
        unlocked = client.post(
            f"{root}/progression/graphs/skill_tree/nodes/{node}/unlock",
            json={"game_profile_id": "profile-1"},
            headers={"Idempotency-Key": key},
        )
        assert unlocked.status_code == 201
    projection = client.get(
        f"{root}/progression?game_profile_id=profile-1&graph_id=skill_tree"
    ).json()
    assert projection["state_version"] == 3
    assert projection["nodes"]["leaf_node"]["status"] == "unlocked"
    started = client.post(
        f"{root}/quests/quest_intro/start",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "s1"},
    )
    assert started.status_code == 201
    completed = client.post(
        f"{root}/quests/quest_intro/objectives/obj_main/complete",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "s2"},
    )
    assert completed.json()["status"] == "completed"
    claimed = client.post(
        f"{root}/quests/quest_intro/claim",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "s3"},
    )
    assert claimed.json()["status"] == "claimed"
    assert app.state.granted[0]["quest_id"] == "quest_intro"
    achievements = client.get(f"{root}/achievements?game_profile_id=profile-1").json()
    assert achievements["achievements"]["slay_100"]["progress"] == 0


def test_completion_after_unlock_projects_completed_nodes() -> None:
    client = TestClient(build_app())
    root = "/api/v1/games/game-1/players/player-1"
    client.post(
        f"{root}/progression/graphs/skill_tree/nodes/root_node/unlock",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "u1"},
    )
    completed = client.post(
        f"{root}/progression/graphs/skill_tree/nodes/root_node/complete",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "c1"},
    )
    assert completed.status_code == 201
    assert completed.json()["status"] == "completed"
