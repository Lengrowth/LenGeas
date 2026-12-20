from __future__ import annotations

from datetime import UTC, datetime

import pytest

from packages.domain.achievements import (
    AchievementDefinition,
    AchievementError,
    InMemoryAchievementRepository,
    achievement_backfill,
)
from packages.domain.cross_game import CrossGameContract, InMemoryCrossGameService, SourceEvent
from packages.domain.player_state import PlayerStateScope

NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)
SCOPE = PlayerStateScope("studio-1", "game-1", "player-1", "profile-1")
DIGEST = "sha256:definition-1"


def definitions_fixture() -> dict[str, AchievementDefinition]:
    return {
        "slay_100": AchievementDefinition(
            "slay_100",
            progress_target=3,
            progress_event_type="combat.enemy_slain.v1",
        ),
        "secret_room": AchievementDefinition(
            "secret_room",
            progress_target=1,
            hidden=True,
        ),
        "weekly_champion": AchievementDefinition(
            "weekly_champion",
            progress_target=1,
            repeatable=True,
        ),
        "global_patron": AchievementDefinition(
            "global_patron",
            progress_target=1,
            scope="global",
        ),
    }


def test_progress_tracks_events_and_ignores_duplicates() -> None:
    repository = InMemoryAchievementRepository()
    definitions = definitions_fixture()
    repository.track(
        SCOPE, definitions, {"event_id": "e1", "type": "combat.enemy_slain.v1"}, logical_now=NOW
    )
    repository.track(
        SCOPE, definitions, {"event_id": "e1", "type": "combat.enemy_slain.v1"}, logical_now=NOW
    )
    repository.track(
        SCOPE, definitions, {"event_id": "e2", "type": "combat.enemy_slain.v1"}, logical_now=NOW
    )
    projection = repository.projection(SCOPE, definitions)
    assert projection["achievements"]["slay_100"]["progress"] == 2
    assert projection["achievements"]["slay_100"]["unlocked"] is False


def test_auto_unlock_fires_once_and_rejects_replay_for_non_repeatable() -> None:
    repository = InMemoryAchievementRepository()
    definitions = definitions_fixture()
    for index in range(3):
        repository.track(
            SCOPE,
            definitions,
            {"event_id": f"e{index}", "type": "combat.enemy_slain.v1"},
            logical_now=NOW,
        )
    projection = repository.projection(SCOPE, definitions)
    assert projection["achievements"]["slay_100"]["unlocked"] is True
    with pytest.raises(AchievementError, match="achievement_already_unlocked"):
        repository.unlock(
            SCOPE,
            definitions,
            "slay_100",
            idempotency_key="manual",
            logical_now=NOW,
            requirements_met=True,
            actor_id="actor",
        )


def test_repeatable_achievements_count_multiple_unlocks() -> None:
    repository = InMemoryAchievementRepository()
    definitions = definitions_fixture()
    first = repository.unlock(
        SCOPE,
        definitions,
        "weekly_champion",
        idempotency_key="w1",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    second = repository.unlock(
        SCOPE,
        definitions,
        "weekly_champion",
        idempotency_key="w2",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    assert first.times_unlocked == 1
    assert second.times_unlocked == 2


def test_hidden_achievements_are_never_disclosed_before_unlock() -> None:
    repository = InMemoryAchievementRepository()
    definitions = definitions_fixture()
    locked = repository.projection(SCOPE, definitions)
    assert "secret_room" not in locked["achievements"]
    repository.unlock(
        SCOPE,
        definitions,
        "secret_room",
        idempotency_key="s1",
        logical_now=NOW,
        requirements_met=True,
        actor_id="actor",
    )
    revealed = repository.projection(SCOPE, definitions)
    assert revealed["achievements"]["secret_room"]["unlocked"] is True
    assert revealed["hidden_unlocked"] == 1


def test_global_grant_requires_approved_cross_game_delivery() -> None:
    repository = InMemoryAchievementRepository()
    definitions = definitions_fixture()
    cross_game = InMemoryCrossGameService()
    contract = CrossGameContract(
        "contract-1",
        "studio-1",
        "game-0",
        "game-1",
        frozenset({"achievement.unlocked.v1"}),
        "achievement.grant_global",
        frozenset({"achievement_id", "definition_digest"}),
        {},
        10,
        "approved",
    )
    cross_game.approve(contract)
    source_event = SourceEvent(
        "event-1",
        "achievement.unlocked.v1",
        "studio-1",
        "game-0",
        "player-1",
        {"achievement_id": "global_patron", "definition_digest": DIGEST},
        "sha256:source",
        NOW,
    )
    granted = repository.grant_global(
        SCOPE,
        definitions,
        "global_patron",
        cross_game=cross_game,
        contract=contract,
        source_event=source_event,
        logical_now=NOW,
        actor_id="actor",
    )
    assert granted.unlocked is True
    with pytest.raises(AchievementError, match="cross_game_delivery_failed"):
        repository.grant_global(
            SCOPE,
            definitions,
            "global_patron",
            cross_game=cross_game,
            contract=CrossGameContract(
                "contract-2",
                "studio-1",
                "game-0",
                "game-1",
                frozenset({"achievement.unlocked.v1"}),
                "achievement.grant_global",
                frozenset({"achievement_id", "definition_digest"}),
                {},
                10,
                "approved",
            ),
            source_event=SourceEvent(
                "event-2",
                "achievement.unlocked.v1",
                "studio-1",
                "game-0",
                "player-1",
                {"achievement_id": "global_patron", "definition_digest": DIGEST},
                "sha256:source",
                NOW,
            ),
            logical_now=NOW,
            actor_id="actor",
        )
    with pytest.raises(AchievementError, match="achievement_scope_not_global"):
        repository.grant_global(
            SCOPE,
            definitions,
            "slay_100",
            cross_game=cross_game,
            contract=contract,
            source_event=source_event,
            logical_now=NOW,
            actor_id="actor",
        )


def test_backfill_recomputes_progress_and_unlocks_from_history() -> None:
    definitions = definitions_fixture()
    history = [
        {
            "event_id": "h1",
            "type": "achievement.progressed.v1",
            "achievement_id": "slay_100",
            "progress": 2,
            "occurred_at": "2026-10-20T11:00:00Z",
        },
        {
            "event_id": "h2",
            "type": "achievement.unlocked.v1",
            "achievement_id": "slay_100",
            "times_unlocked": 1,
            "occurred_at": "2026-10-20T11:30:00Z",
        },
        {
            "event_id": "h3",
            "type": "achievement.progressed.v1",
            "achievement_id": "secret_room",
            "progress": 1,
            "occurred_at": "2026-10-20T12:00:00Z",
        },
    ]
    rebuilt = achievement_backfill(definitions, history)
    assert rebuilt["slay_100"]["progress"] == 3
    assert rebuilt["slay_100"]["unlocked"] is True
    assert rebuilt["secret_room"]["progress"] == 1
    assert rebuilt["weekly_champion"]["progress"] == 0
    assert rebuilt["global_patron"]["unlocked"] is False
