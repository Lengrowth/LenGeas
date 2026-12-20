from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.player_state import PlayerStateScope
from packages.domain.quests import (
    InMemoryQuestRepository,
    QuestDefinition,
    QuestError,
    QuestObjective,
    quest_projection_from_events,
)

NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)
SCOPE = PlayerStateScope("studio-1", "game-1", "player-1", "profile-1")
DIGEST = "sha256:definition-1"


def quest_fixture(deadline_ms: int | None = None) -> QuestDefinition:
    return QuestDefinition(
        "quest_intro",
        (
            QuestObjective("slay_three", counter_target=3, event_type="combat.enemy_slain.v1"),
            QuestObjective("talk_blacksmith", counter_target=1, event_type="npc.talk.v1"),
        ),
        ({"kind": "resource", "target": {"kind": "resource", "id": "gold"}, "quantity": 10},),
        deadline_ms,
    )


def test_start_pins_definition_and_requires_server_requirements() -> None:
    repository = InMemoryQuestRepository()
    definition = quest_fixture()
    with pytest.raises(QuestError, match="quest_requirements_not_met"):
        repository.start(
            SCOPE,
            definition,
            idempotency_key="q1",
            logical_now=NOW,
            definition_digest=DIGEST,
            requirements_met=False,
            actor_id="actor",
        )
    instance = repository.start(
        SCOPE,
        definition,
        idempotency_key="q1",
        logical_now=NOW,
        definition_digest=DIGEST,
        requirements_met=True,
        actor_id="actor",
    )
    assert instance.status == "active"
    assert instance.definition_digest == DIGEST
    replayed = repository.start(
        SCOPE,
        definition,
        idempotency_key="q1",
        logical_now=NOW,
        definition_digest=DIGEST,
        requirements_met=True,
        actor_id="actor",
    )
    assert replayed.started_at == instance.started_at
    with pytest.raises(QuestError, match="idempotency_conflict"):
        repository.start(
            SCOPE,
            definition,
            idempotency_key="q1",
            logical_now=NOW,
            definition_digest="sha256:other",
            requirements_met=True,
            actor_id="actor",
        )


def test_counters_advance_in_order_and_ignore_duplicate_events() -> None:
    repository = InMemoryQuestRepository()
    definition = quest_fixture()
    repository.start(
        SCOPE,
        definition,
        idempotency_key="start",
        logical_now=NOW,
        definition_digest=DIGEST,
        requirements_met=True,
        actor_id="actor",
    )
    definitions = {"quest_intro": definition}
    first = repository.apply_event(
        SCOPE,
        {"event_id": "e1", "type": "combat.enemy_slain.v1"},
        definitions=definitions,
        logical_now=NOW,
    )
    duplicate = repository.apply_event(
        SCOPE,
        {"event_id": "e1", "type": "combat.enemy_slain.v1"},
        definitions=definitions,
        logical_now=NOW,
    )
    second = repository.apply_event(
        SCOPE,
        {"event_id": "e2", "type": "combat.enemy_slain.v1"},
        definitions=definitions,
        logical_now=NOW,
    )
    other = repository.apply_event(
        SCOPE,
        {"event_id": "e3", "type": "unrelated.event.v1"},
        definitions=definitions,
        logical_now=NOW,
    )
    assert first == ("quest_intro",)
    assert duplicate == ()
    assert second == ("quest_intro",)
    assert other == ()
    progress = repository.projection(SCOPE)["quest_intro"]["progress"]
    assert progress["slay_three"] == 2


def test_quest_completes_when_all_objectives_reach_targets() -> None:
    repository = InMemoryQuestRepository()
    definition = quest_fixture()
    repository.start(
        SCOPE,
        definition,
        idempotency_key="start",
        logical_now=NOW,
        definition_digest=DIGEST,
        requirements_met=True,
        actor_id="actor",
    )
    definitions = {"quest_intro": definition}
    for index in range(3):
        repository.apply_event(
            SCOPE,
            {"event_id": f"slay-{index}", "type": "combat.enemy_slain.v1"},
            definitions=definitions,
            logical_now=NOW,
        )
    repository.apply_event(
        SCOPE,
        {"event_id": "talk-1", "type": "npc.talk.v1"},
        definitions=definitions,
        logical_now=NOW,
    )
    projection = repository.projection(SCOPE)["quest_intro"]
    assert projection["status"] == "completed"
    assert projection["completed_objectives"] == ["slay_three", "talk_blacksmith"]


def test_action_counters_subscribe_to_named_actions() -> None:
    definition = QuestDefinition(
        "quest_mine",
        (QuestObjective("mine_ten", counter_target=2, action_id="mine_vein"),),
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
    updated = repository.apply_event(
        SCOPE,
        {"event_id": "a1", "action_id": "mine_vein"},
        definitions={"quest_mine": definition},
        logical_now=NOW,
    )
    duplicate = repository.apply_event(
        SCOPE,
        {"event_id": "a1", "action_id": "mine_vein"},
        definitions={"quest_mine": definition},
        logical_now=NOW,
    )
    assert updated == ("quest_mine",)
    assert duplicate == ()
    assert repository.projection(SCOPE)["quest_mine"]["status"] == "active"
    repository.apply_event(
        SCOPE,
        {"event_id": "a2", "action_id": "mine_vein"},
        definitions={"quest_mine": definition},
        logical_now=NOW,
    )
    assert repository.projection(SCOPE)["quest_mine"]["status"] == "completed"


def test_deadline_expires_active_quests_and_blocks_claims() -> None:
    definition = quest_fixture(deadline_ms=1_000)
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
    definitions = {"quest_intro": definition}
    repository.apply_event(
        SCOPE,
        {"event_id": "late", "type": "combat.enemy_slain.v1"},
        definitions=definitions,
        logical_now=NOW + timedelta(seconds=2),
    )
    projection = repository.projection(SCOPE)["quest_intro"]
    assert projection["status"] == "expired"
    assert projection["progress"]["slay_three"] == 0
    with pytest.raises(QuestError, match="quest_expired"):
        repository.claim(
            SCOPE,
            definitions,
            "quest_intro",
            idempotency_key="claim",
            logical_now=NOW + timedelta(seconds=3),
            actor_id="actor",
        )


def test_claim_grants_rewards_exactly_once() -> None:
    repository = InMemoryQuestRepository()
    definition = quest_fixture()
    repository.start(
        SCOPE,
        definition,
        idempotency_key="start",
        logical_now=NOW,
        definition_digest=DIGEST,
        requirements_met=True,
        actor_id="actor",
    )
    definitions = {"quest_intro": definition}
    repository.complete_objective(
        SCOPE,
        definitions,
        "quest_intro",
        "slay_three",
        idempotency_key="o1",
        logical_now=NOW,
        definition_digest=DIGEST,
        actor_id="actor",
    )
    repository.complete_objective(
        SCOPE,
        definitions,
        "quest_intro",
        "talk_blacksmith",
        idempotency_key="o2",
        logical_now=NOW,
        definition_digest=DIGEST,
        actor_id="actor",
    )
    grants: list[dict[str, object]] = []

    def granter(payload: dict[str, object]) -> None:
        grants.append(dict(payload))

    claimed = repository.claim(
        SCOPE,
        definitions,
        "quest_intro",
        idempotency_key="claim",
        logical_now=NOW,
        reward_granter=granter,
        actor_id="actor",
    )
    with pytest.raises(QuestError, match="quest_already_claimed"):
        repository.claim(
            SCOPE,
            definitions,
            "quest_intro",
            idempotency_key="claim-2",
            logical_now=NOW,
            reward_granter=granter,
            actor_id="actor",
        )
    assert claimed.status == "claimed"
    assert len(grants) == 1
    assert grants[0]["quest_id"] == "quest_intro"


def test_definition_pinning_rejects_objective_writes_from_other_digests() -> None:
    repository = InMemoryQuestRepository()
    definition = quest_fixture()
    repository.start(
        SCOPE,
        definition,
        idempotency_key="start",
        logical_now=NOW,
        definition_digest=DIGEST,
        requirements_met=True,
        actor_id="actor",
    )
    with pytest.raises(QuestError, match="quest_definition_pin_conflict"):
        repository.complete_objective(
            SCOPE,
            {"quest_intro": definition},
            "quest_intro",
            "slay_three",
            idempotency_key="o1",
            logical_now=NOW,
            definition_digest="sha256:newer",
            actor_id="actor",
        )


def test_quest_projection_rebuilds_from_event_stream() -> None:
    repository = InMemoryQuestRepository()
    definition = quest_fixture()
    repository.start(
        SCOPE,
        definition,
        idempotency_key="start",
        logical_now=NOW,
        definition_digest=DIGEST,
        requirements_met=True,
        actor_id="actor",
    )
    repository.complete_objective(
        SCOPE,
        {"quest_intro": definition},
        "quest_intro",
        "slay_three",
        idempotency_key="o1",
        logical_now=NOW,
        definition_digest=DIGEST,
        actor_id="actor",
    )
    rebuilt = quest_projection_from_events(repository.events())
    assert rebuilt["quest_intro"]["status"] == "active"
    assert rebuilt["quest_intro"]["completed_objectives"] == ["slay_three"]
    assert rebuilt["quest_intro"]["definition_digest"] == DIGEST
