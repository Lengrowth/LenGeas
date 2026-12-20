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


def actor_fixture() -> Actor:
    return Actor(
        "actor-1",
        ActorKind.ACCOUNT,
        "studio-1",
        roles=frozenset({MembershipRole.DEVELOPER}),
        game_ids=frozenset({"game-1"}),
        environments=frozenset({Environment.TESTING}),
    )


def app_fixture() -> FastAPI:
    actor = actor_fixture()
    graph = ProgressionGraph.build(
        "skill_tree",
        [
            ProgressionNode("root_node", "skill_tree", entry=True),
            ProgressionNode("leaf_node", "skill_tree", dependencies=("root_node",)),
        ],
    )
    quest_definitions = {
        "quest_intro": QuestDefinition(
            "quest_intro",
            (QuestObjective("slay_three", counter_target=1, event_type="combat.enemy_slain.v1"),),
            ({"kind": "resource", "target": {"kind": "resource", "id": "gold"}, "quantity": 10},),
        )
    }
    achievement_definitions = {
        "slay_100": AchievementDefinition(
            "slay_100",
            progress_target=2,
            progress_event_type="combat.enemy_slain.v1",
        ),
        "secret_room": AchievementDefinition("secret_room", hidden=True),
    }

    async def trusted_identity() -> tuple[Actor, Environment]:
        return actor, Environment.TESTING

    async def graph_provider(graph_id: str) -> ProgressionGraph:
        return graph

    async def quest_provider() -> Any:
        return quest_definitions

    async def achievement_provider() -> Any:
        return achievement_definitions

    async def requirement_evaluator(graph_id: str, node_id: str, player_id: str) -> bool:
        return True

    async def digest_provider() -> str:
        return DIGEST

    async def reward_granter(payload: Any) -> Any:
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
    return app


def client_fixture() -> TestClient:
    return TestClient(app_fixture())


def test_progression_projection_contract_shape() -> None:
    client = client_fixture()
    response = client.get(
        "/api/v1/games/game-1/players/player-1/progression"
        "?game_profile_id=profile-1&graph_id=skill_tree"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["graph_id"] == "skill_tree"
    assert set(body["nodes"]["root_node"]) == {
        "node_id",
        "status",
        "unlocked_at",
        "times_unlocked",
        "completed_at",
    }
    assert body["nodes"]["root_node"]["status"] == "locked"


def test_unlock_contract_returns_receipt_and_replays_identically() -> None:
    client = client_fixture()
    url = (
        "/api/v1/games/game-1/players/player-1/progression/graphs/skill_tree/nodes/root_node/unlock"
    )
    first = client.post(
        url, json={"game_profile_id": "profile-1"}, headers={"Idempotency-Key": "k1"}
    )
    assert first.status_code == 201
    receipt = first.json()
    assert set(receipt) == {
        "receipt_id",
        "graph_id",
        "node_id",
        "status",
        "state_version",
        "times_unlocked",
        "event_ids",
        "occurred_at",
    }
    replay = client.post(
        url, json={"game_profile_id": "profile-1"}, headers={"Idempotency-Key": "k1"}
    )
    assert replay.status_code == 201
    assert replay.json() == receipt


def test_unlock_requires_idempotency_key_and_known_node() -> None:
    client = client_fixture()
    missing = client.post(
        "/api/v1/games/game-1/players/player-1/progression/graphs/skill_tree/nodes/root_node/unlock",
        json={"game_profile_id": "profile-1"},
    )
    assert missing.status_code == 422
    unknown = client.post(
        "/api/v1/games/game-1/players/player-1/progression/graphs/skill_tree/nodes/ghost_node/unlock",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "k2"},
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "unknown_progression_node"


def test_quest_start_objective_claim_contract() -> None:
    client = client_fixture()
    root = "/api/v1/games/game-1/players/player-1"
    started = client.post(
        f"{root}/quests/quest_intro/start",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "q1"},
    )
    assert started.status_code == 201
    assert started.json()["status"] == "active"
    assert started.json()["definition_digest"] == DIGEST
    completed = client.post(
        f"{root}/quests/quest_intro/objectives/slay_three/complete",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "q2"},
    )
    assert completed.status_code == 201
    assert completed.json()["status"] == "completed"
    early_claim = client.post(
        f"{root}/quests/quest_intro/claim",
        json={"game_profile_id": "profile-1"},
        headers={"Idempotency-Key": "q3"},
    )
    assert early_claim.status_code == 201
    assert early_claim.json()["status"] == "claimed"
    listed = client.get(f"{root}/quests?game_profile_id=profile-1")
    assert listed.status_code == 200
    assert listed.json()["quest_intro"]["status"] == "claimed"


def test_achievement_projection_hides_locked_hidden_entries() -> None:
    client = client_fixture()
    response = client.get(
        "/api/v1/games/game-1/players/player-1/achievements?game_profile_id=profile-1"
    )
    assert response.status_code == 200
    body = response.json()
    assert "secret_room" not in body["achievements"]
    assert body["achievements"]["slay_100"]["progress"] == 0


def test_request_body_rejects_unknown_fields() -> None:
    client = client_fixture()
    response = client.post(
        "/api/v1/games/game-1/players/player-1/progression/graphs/skill_tree/nodes/root_node/unlock",
        json={"game_profile_id": "profile-1", "requirements_met": True},
        headers={"Idempotency-Key": "k9"},
    )
    assert response.status_code == 422
