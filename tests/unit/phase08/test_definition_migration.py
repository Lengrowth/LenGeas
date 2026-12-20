from __future__ import annotations

from datetime import UTC, datetime

import pytest

from packages.domain.definition_migration import (
    InMemoryMigrationService,
    MigrationError,
    check_compatibility,
)
from packages.domain.registry import ActorRef, InMemoryDefinitionRegistry

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
OWNER = ActorRef("owner-1", "account")


def registry_with_versions(count: int) -> InMemoryDefinitionRegistry:
    registry = InMemoryDefinitionRegistry()
    for _ in range(count):
        draft = registry.create_draft("game_1", "studio-1", {"n": 1}, OWNER, reason="seed", now=NOW)
        registry.freeze_draft(draft.draft_id, OWNER, reason="seed", now=NOW)
        registry.create_version(
            draft.draft_id,
            schema_digest="a" * 64,
            engine_range="^1.0.0",
            module_locks=(),
            localization_digests={},
            actor=OWNER,
            reason="seed",
            now=NOW,
        )
    return registry


class ChannelReader:
    def __init__(self, version: int | None) -> None:
        self._version = version

    def __call__(self, game_id: str) -> object:
        class Channel:
            current_version = self._version

        return Channel()


def test_compatibility_rules() -> None:
    assert check_compatibility(
        target_version=2,
        target_save_schema=1,
        target_engine_range="^1.0.0",
        current_version=1,
        current_save_schema=1,
        current_engine="1.2.0",
    ).accepted
    assert not check_compatibility(
        target_version=1,
        target_save_schema=1,
        target_engine_range="^1.0.0",
        current_version=2,
        current_save_schema=1,
        current_engine="1.2.0",
    ).accepted
    assert not check_compatibility(
        target_version=2,
        target_save_schema=1,
        target_engine_range="^1.0.0",
        current_version=1,
        current_save_schema=2,
        current_engine="1.2.0",
    ).accepted
    assert not check_compatibility(
        target_version=2,
        target_save_schema=1,
        target_engine_range="^1.0.0",
        current_version=1,
        current_save_schema=1,
        current_engine="2.0.0",
    ).accepted


def test_session_pinning_uses_channel_definition() -> None:
    registry = registry_with_versions(2)
    migration = InMemoryMigrationService(registry)
    pin = migration.pin_session("game_1", "player-1", ChannelReader(2))
    assert pin.version == 2
    assert migration.pin("game_1", "player-1").bundle_digest


def test_pin_rejects_empty_channel() -> None:
    migration = InMemoryMigrationService(registry_with_versions(1))
    with pytest.raises(MigrationError, match="channel_empty"):
        migration.pin_session("game_1", "player-1", ChannelReader(None))


def test_migration_is_idempotent_per_player_pair() -> None:
    registry = registry_with_versions(2)
    migration = InMemoryMigrationService(registry)
    migration.pin_session("game_1", "player-1", ChannelReader(1))
    first = migration.migrate_player(
        "game_1",
        "player-1",
        2,
        current_save_schema=1,
        current_engine="1.2.0",
        actor=OWNER,
        reason="feature rollout",
    )
    second = migration.migrate_player(
        "game_1",
        "player-1",
        2,
        current_save_schema=1,
        current_engine="1.2.0",
        actor=OWNER,
        reason="retry",
    )
    assert first.status == "migrated"
    assert second == first


def test_incompatible_migration_is_blocked_with_reason() -> None:
    registry = registry_with_versions(2)
    migration = InMemoryMigrationService(registry)
    migration.pin_session("game_1", "player-1", ChannelReader(1))
    result = migration.migrate_player(
        "game_1",
        "player-1",
        2,
        current_save_schema=3,
        current_engine="1.2.0",
        actor=OWNER,
        reason="rollout",
    )
    assert result.status == "blocked"
    assert result.detail == "save_schema_incompatible"


def test_migration_requires_reason() -> None:
    migration = InMemoryMigrationService(registry_with_versions(1))
    with pytest.raises(MigrationError, match="migration_reason_required"):
        migration.migrate_player(
            "game_1",
            "player-1",
            1,
            current_save_schema=1,
            current_engine="1.0.0",
            actor=OWNER,
            reason="",
        )


def test_rollback_across_incompatible_save_state_is_blocked() -> None:
    registry = registry_with_versions(2)
    migration = InMemoryMigrationService(registry)
    migration.pin_session("game_1", "player-1", ChannelReader(2))
    result = migration.migrate_player(
        "game_1",
        "player-1",
        1,
        current_save_schema=1,
        current_engine="1.0.0",
        actor=OWNER,
        reason="attempted rollback",
    )
    assert result.status == "blocked"
    assert result.detail == "definition_rollback_incompatible"
    assert migration.pin("game_1", "player-1").version == 2


def test_mixed_version_players_report_per_player_status() -> None:
    registry = registry_with_versions(2)
    migration = InMemoryMigrationService(registry)
    migration.pin_session("game_1", "player-1", ChannelReader(1))
    migration.pin_session("game_1", "player-2", ChannelReader(1))
    first = migration.migrate_player(
        "game_1",
        "player-1",
        2,
        current_save_schema=1,
        current_engine="1.0.0",
        actor=OWNER,
        reason="rollout",
    )
    second = migration.migrate_player(
        "game_1",
        "player-2",
        2,
        current_save_schema=5,
        current_engine="1.0.0",
        actor=OWNER,
        reason="rollout",
    )
    assert first.status == "migrated"
    assert second.status == "blocked"
    statuses = [item.status for item in migration.migration_status("game_1", "player-2")]
    assert statuses == ["blocked"]


def test_engine_range_uses_caret_semantics() -> None:
    registry = registry_with_versions(2)
    migration = InMemoryMigrationService(registry)
    migration.pin_session("game_1", "player-1", ChannelReader(1))
    result = migration.migrate_player(
        "game_1",
        "player-1",
        2,
        current_save_schema=1,
        current_engine="1.9.9",
        actor=OWNER,
        reason="rollout",
    )
    assert result.status == "migrated"


def test_migration_events_are_recorded() -> None:
    registry = registry_with_versions(2)
    migration = InMemoryMigrationService(registry)
    migration.pin_session("game_1", "player-1", ChannelReader(1))
    migration.migrate_player(
        "game_1",
        "player-1",
        2,
        current_save_schema=1,
        current_engine="1.0.0",
        actor=OWNER,
        reason="rollout",
    )
    types = [event["type"] for event in migration.events()]
    assert "definition.pinned.v1" in types
    assert "definition.player_migrated.migrated.v1" in types
