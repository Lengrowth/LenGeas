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


def build_app(evaluator_result: bool = True) -> FastAPI:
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
            ProgressionNode("gate_node", "skill_tree", dependencies=("root_node",), required=True),
        ],
    )
    quests = {
        "quest_intro": QuestDefinition(
            "quest_intro",
            (QuestObjective("obj_main", counter_target=1),),
        )
    }
    achievements = {
        "secret_room": AchievementDefinition("secret_room", hidden=True),
    }

    async def trusted_identity() -> tuple[Actor, Environment]:
        return actor, Environment.TESTING

    async def graph_provider(graph_id: str) -> ProgressionGraph:
        if graph_id != "skill_tree":
            raise RuntimeError("unknown graph")
        return graph

    async def quest_provider() -> Any:
        return quests

    async def achievement_provider() -> Any:
        return achievements

    async def requirement_evaluator(graph_id: str, node_id: str, player_id: str) -> bool:
        return evaluator_result

    async def digest_provider() -> str:
        return DIGEST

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
            logical_clock=lambda: NOW,
        )
    )
    return app


def test_unauthenticated_requests_fail_closed() -> None:
    async def unauthenticated() -> Any:
        raise RuntimeError("missing trusted identity")

    app = FastAPI()

    async def provider(graph_id: str) -> Any:
        raise RuntimeError("never reached")

    app.include_router(
        create_progression_router(
            InMemoryProgressionRepository(),
            InMemoryQuestRepository(),
            InMemoryAchievementRepository(),
            unauthenticated,
            provider,
            provider,
            provider,
            provider,
            provider,
        )
    )
    response = TestClient(app).get(
        "/api/v1/games/game-1/players/player-1/progression"
        "?game_profile_id=profile-1&graph_id=skill_tree"
    )
    assert response.status_code == 401


def test_cross_tenant_player_access_is_denied() -> None:
    client = TestClient(build_app())
    foreign = client.get(
        "/api/v1/games/game-9/players/player-1/progression"
        "?game_profile_id=profile-1&graph_id=skill_tree"
    )
    assert foreign.status_code == 403


def test_hidden_achievement_existence_is_not_disclosed() -> None:
    client = TestClient(build_app())
    body = client.get(
        "/api/v1/games/game-1/players/player-1/achievements?game_profile_id=profile-1"
    ).json()
    assert "secret_room" not in body["achievements"]
    assert "secret_room" not in str(body).replace("hidden_unlocked", "")


def test_server_side_requirement_gate_cannot_be_bypassed_by_request_fields() -> None:
    client = TestClient(build_app(evaluator_result=False))
    response = client.post(
        "/api/v1/games/game-1/players/player-1/progression/graphs/skill_tree/nodes/root_node/unlock",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "k1"},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "progression_requirements_not_met"
    injected = client.post(
        "/api/v1/games/game-1/players/player-1/progression/graphs/skill_tree/nodes/root_node/unlock",
        json={"game_profile_id": "profile-1", "requirements_met": True},
        headers={"Idempotency-Key": "k1"},
    )
    assert injected.status_code == 422
    tampered = client.post(
        "/api/v1/games/game-1/players/player-1/quests/quest_intro/start",
        json={"game_profile_id": "profile-1", "definition_digest": "sha256:attacker"},
        headers={"Idempotency-Key": "k2"},
    )
    assert tampered.status_code == 422


def test_unknown_graph_and_quest_ids_fail_closed() -> None:
    client = TestClient(build_app())
    unknown_graph = client.get(
        "/api/v1/games/game-1/players/player-1/progression"
        "?game_profile_id=profile-1&graph_id=ghost_graph"
    )
    assert unknown_graph.status_code == 404
    assert unknown_graph.json()["detail"]["code"] == "unknown_progression_graph"
    unknown_quest = client.post(
        "/api/v1/games/game-1/players/player-1/quests/ghost_quest/start",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "k3"},
    )
    assert unknown_quest.status_code == 404
    assert unknown_quest.json()["detail"]["code"] == "unknown_quest"
