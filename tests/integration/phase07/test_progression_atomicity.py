from __future__ import annotations

import threading
from datetime import UTC, datetime

from packages.domain.achievements import (
    AchievementDefinition,
    InMemoryAchievementRepository,
)
from packages.domain.player_state import PlayerStateScope
from packages.domain.progression import (
    InMemoryProgressionRepository,
    ProgressionError,
    ProgressionGraph,
    ProgressionNode,
)
from packages.domain.quests import (
    InMemoryQuestRepository,
    QuestDefinition,
    QuestError,
    QuestObjective,
)

NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)
SCOPE = PlayerStateScope("studio-1", "game-1", "player-1", "profile-1")
DIGEST = "sha256:definition-1"


def test_concurrent_duplicate_unlock_grants_exactly_one_status() -> None:
    graph = ProgressionGraph.build(
        "ggg", [ProgressionNode("alpha", "ggg", entry=True, repeat_policy="repeatable")]
    )
    repository = InMemoryProgressionRepository()
    results: list[str] = []
    errors: list[str] = []
    lock = threading.Lock()

    def unlock(key: str) -> None:
        try:
            receipt = repository.unlock(
                SCOPE,
                graph,
                "alpha",
                idempotency_key=key,
                logical_now=NOW,
                requirements_met=True,
                actor_id="actor",
            )
            with lock:
                results.append(receipt.status)
        except ProgressionError as error:
            with lock:
                errors.append(str(error))

    threads = [threading.Thread(target=unlock, args=(f"k{index}",)) for index in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 12
    assert all(error == "progression_node_already_unlocked" for error in errors)
    projection = repository.projection(SCOPE, graph)
    assert projection["nodes"]["alpha"]["times_unlocked"] == 12
    assert projection["state_version"] == 12


def test_concurrent_once_node_unlock_yields_single_win() -> None:
    graph = ProgressionGraph.build("ggg", [ProgressionNode("alpha", "ggg", entry=True)])
    repository = InMemoryProgressionRepository()
    wins: list[str] = []
    rejects: list[str] = []
    lock = threading.Lock()

    def unlock(key: str) -> None:
        try:
            receipt = repository.unlock(
                SCOPE,
                graph,
                "alpha",
                idempotency_key=key,
                logical_now=NOW,
                requirements_met=True,
                actor_id="actor",
            )
            with lock:
                wins.append(receipt.receipt_id)
        except ProgressionError as error:
            with lock:
                rejects.append(str(error))

    threads = [threading.Thread(target=unlock, args=(f"k{index}",)) for index in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(wins) == 1
    assert all(error == "progression_node_already_unlocked" for error in rejects)
    assert repository.projection(SCOPE, graph)["nodes"]["alpha"]["times_unlocked"] == 1


def test_concurrent_quest_claim_grants_rewards_exactly_once() -> None:
    definitions = {
        "quest_intro": QuestDefinition(
            "quest_intro",
            (QuestObjective("obj_main", counter_target=1),),
            ({"kind": "resource"},),
        )
    }
    repository = InMemoryQuestRepository()
    repository.start(
        SCOPE,
        definitions["quest_intro"],
        idempotency_key="start",
        logical_now=NOW,
        definition_digest=DIGEST,
        requirements_met=True,
        actor_id="actor",
    )
    repository.complete_objective(
        SCOPE,
        definitions,
        "quest_intro",
        "obj_main",
        idempotency_key="obj",
        logical_now=NOW,
        definition_digest=DIGEST,
        actor_id="actor",
    )
    grants: list[dict[str, object]] = []
    lock = threading.Lock()

    def grant(payload: dict[str, object]) -> None:
        with lock:
            grants.append(dict(payload))

    claims: list[str] = []
    rejects: list[str] = []

    def claim(key: str) -> None:
        try:
            instance = repository.claim(
                SCOPE,
                definitions,
                "quest_intro",
                idempotency_key=key,
                logical_now=NOW,
                reward_granter=grant,
                actor_id="actor",
            )
            with lock:
                claims.append(instance.status)
        except QuestError as error:
            with lock:
                rejects.append(str(error))

    threads = [threading.Thread(target=claim, args=(f"c{index}",)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert claims == ["claimed"]
    assert all(error == "quest_already_claimed" for error in rejects)
    assert len(grants) == 1


def test_concurrent_achievement_unlock_is_idempotent_per_key() -> None:
    definitions = {
        "slay_100": AchievementDefinition("slay_100", progress_target=1),
    }
    repository = InMemoryAchievementRepository()
    wins: list[int] = []
    rejects: list[str] = []
    lock = threading.Lock()

    def unlock(key: str) -> None:
        try:
            progress = repository.unlock(
                SCOPE,
                definitions,
                "slay_100",
                idempotency_key=key,
                logical_now=NOW,
                requirements_met=True,
                actor_id="actor",
            )
            with lock:
                wins.append(progress.times_unlocked)
        except Exception as error:  # noqa: BLE001 - thread boundary collects all outcomes
            with lock:
                rejects.append(str(error))

    threads = [threading.Thread(target=unlock, args=(f"a{index}",)) for index in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert wins == [1]
    assert all("achievement_already_unlocked" in error for error in rejects)
    projection = repository.projection(SCOPE, definitions)
    assert projection["achievements"]["slay_100"]["times_unlocked"] == 1
