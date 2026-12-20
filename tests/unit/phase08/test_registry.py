from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.registry import (
    ActorRef,
    InMemoryDefinitionRegistry,
    InMemoryModuleRegistry,
    ModuleLock,
    ModuleRelease,
    ModuleRequirement,
    RegistryError,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
OWNER = ActorRef("owner-1", "account")
AI = ActorRef("agent-1", "ai_agent")


def freeze_version(
    registry: InMemoryDefinitionRegistry, *, locks: tuple[ModuleLock, ...] = ()
) -> int:
    draft = registry.create_draft("game_1", "studio-1", {"game": {}}, OWNER, reason="seed", now=NOW)
    registry.freeze_draft(draft.draft_id, OWNER, reason="seed", now=NOW)
    version = registry.create_version(
        draft.draft_id,
        schema_digest="a" * 64,
        engine_range="^1.0.0",
        module_locks=locks,
        localization_digests={"en": "b" * 64},
        actor=OWNER,
        reason="seed",
        now=NOW,
    )
    return version.version


def test_published_definitions_are_immutable() -> None:
    registry = InMemoryDefinitionRegistry()
    number = freeze_version(registry)
    registry.transition_version("game_1", number, "testing", OWNER, reason="promote", now=NOW)
    registry.transition_version("game_1", number, "staging", OWNER, reason="stage", now=NOW)
    registry.transition_version("game_1", number, "published", OWNER, reason="publish", now=NOW)
    with pytest.raises(RegistryError, match="definition_version_immutable"):
        registry.transition_version("game_1", number, "draft", OWNER, reason="tamper", now=NOW)
    with pytest.raises(RegistryError, match="definition_version_immutable"):
        registry.transition_version("game_1", number, "testing", OWNER, reason="tamper", now=NOW)


def test_draft_freeze_locks_mutation() -> None:
    registry = InMemoryDefinitionRegistry()
    draft = registry.create_draft("game_1", "studio-1", {"a": 1}, OWNER, reason="seed", now=NOW)
    registry.patch_draft(draft.draft_id, {"b": 2}, OWNER, reason="edit", now=NOW)
    registry.freeze_draft(draft.draft_id, OWNER, reason="lock", now=NOW)
    with pytest.raises(RegistryError, match="draft_frozen"):
        registry.patch_draft(draft.draft_id, {"c": 3}, OWNER, reason="edit", now=NOW)
    with pytest.raises(RegistryError, match="draft_already_frozen"):
        registry.freeze_draft(draft.draft_id, OWNER, reason="again", now=NOW)


def test_state_machine_rejects_invalid_transitions() -> None:
    registry = InMemoryDefinitionRegistry()
    number = freeze_version(registry)
    with pytest.raises(RegistryError, match="definition_transition_invalid"):
        registry.transition_version("game_1", number, "published", OWNER, reason="skip", now=NOW)
    registry.transition_version("game_1", number, "rejected", OWNER, reason="bad", now=NOW)
    with pytest.raises(RegistryError, match="definition_version_immutable"):
        registry.transition_version("game_1", number, "testing", OWNER, reason="reopen", now=NOW)


def test_channel_requires_published_target_and_is_atomic() -> None:
    registry = InMemoryDefinitionRegistry()
    number = freeze_version(registry)
    with pytest.raises(RegistryError, match="channel_target_not_published"):
        registry.point_channel("game_1", "production", number, OWNER, reason="early", now=NOW)
    registry.transition_version("game_1", number, "testing", OWNER, reason="r", now=NOW)
    registry.transition_version("game_1", number, "staging", OWNER, reason="r", now=NOW)
    registry.transition_version("game_1", number, "published", OWNER, reason="r", now=NOW)
    state = registry.point_channel("game_1", "production", number, OWNER, reason="release", now=NOW)
    assert state.current_version == number
    with pytest.raises(RegistryError, match="invalid_channel"):
        registry.point_channel("game_1", "beta", number, OWNER, reason="bad", now=NOW)


def test_ancestry_and_monotonic_versions() -> None:
    registry = InMemoryDefinitionRegistry()
    first = freeze_version(registry)
    second = freeze_version(registry)
    assert first == 1 and second == 2
    assert registry.read_version("game_1", 2).parent_version == 1
    assert registry.read_version("game_1", 1).parent_version is None


def test_module_registry_resolution_rejects_revoked_and_mismatched() -> None:
    modules = InMemoryModuleRegistry()
    release = ModuleRelease("idle_module", "1.0.0", "c" * 64, "^1.0.0", "sig-1", NOW)
    modules.publish(release, OWNER, reason="release", now=NOW)
    resolved = modules.resolve((ModuleRequirement("idle_module", "1.0.0", "c" * 64),))
    assert resolved[0].module_id == "idle_module"
    with pytest.raises(RegistryError, match="module_digest_mismatch"):
        modules.resolve((ModuleRequirement("idle_module", "1.0.0", "d" * 64),))
    modules.revoke("idle_module", "1.0.0", OWNER, reason="supply chain incident", now=NOW)
    with pytest.raises(RegistryError, match="module_revoked"):
        modules.resolve((ModuleRequirement("idle_module", "1.0.0", "c" * 64),))
    with pytest.raises(RegistryError, match="module_release_already_revoked"):
        modules.revoke("idle_module", "1.0.0", OWNER, reason="again", now=NOW)


def test_module_duplicate_requirements_rejected() -> None:
    modules = InMemoryModuleRegistry()
    modules.publish(
        ModuleRelease("idle_module", "1.0.0", "c" * 64, "^1.0.0", "sig", NOW),
        OWNER,
        reason="release",
        now=NOW,
    )
    requirement = ModuleRequirement("idle_module", "1.0.0", "c" * 64)
    with pytest.raises(RegistryError, match="module_requirement_duplicate"):
        modules.resolve((requirement, requirement))


def test_every_transition_is_audited() -> None:
    registry = InMemoryDefinitionRegistry()
    number = freeze_version(registry)
    registry.transition_version("game_1", number, "testing", OWNER, reason="go", now=NOW)
    events = registry.events()
    types = [event.event_type for event in events]
    assert "registry.draft_created.v1" in types
    assert "registry.draft_frozen.v1" in types
    assert "registry.version_created.v1" in types
    assert "registry.version_transitioned.v1" in types
    assert len(events) == 4


def test_actor_reference_validation() -> None:
    with pytest.raises(RegistryError, match="invalid_registry_actor"):
        ActorRef("owner", "robot")


def test_ai_agents_can_author_but_not_publish() -> None:
    registry = InMemoryDefinitionRegistry()
    draft = registry.create_draft("game_1", "studio-1", {"x": 1}, AI, reason="ai draft", now=NOW)
    assert draft.author.actor_kind == "ai_agent"
    registry.freeze_draft(draft.draft_id, AI, reason="ai freeze", now=NOW)
    version = registry.create_version(
        draft.draft_id,
        schema_digest="a" * 64,
        engine_range="^1.0.0",
        module_locks=(),
        localization_digests={},
        actor=AI,
        reason="ai version",
        now=NOW,
    )
    assert version.version == 1


def test_two_publishers_race_produces_distinct_versions() -> None:
    import threading

    registry = InMemoryDefinitionRegistry()
    versions: list[int] = []

    def publish(key: str) -> None:
        draft = registry.create_draft(
            "game_1", "studio-1", {"who": key}, OWNER, reason="race", now=NOW
        )
        registry.freeze_draft(draft.draft_id, OWNER, reason="race", now=NOW)
        created = registry.create_version(
            draft.draft_id,
            schema_digest="a" * 64,
            engine_range="^1.0.0",
            module_locks=(),
            localization_digests={},
            actor=OWNER,
            reason="race",
            now=NOW,
        )
        versions.append(created.version)

    threads = [threading.Thread(target=publish, args=(str(index),)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(versions) == list(range(1, 9))


def test_channel_pointer_moves_back_and_forward() -> None:
    registry = InMemoryDefinitionRegistry()
    first = freeze_version(registry)
    second = freeze_version(registry)
    for number in (first, second):
        registry.transition_version("game_1", number, "testing", OWNER, reason="r", now=NOW)
        registry.transition_version("game_1", number, "staging", OWNER, reason="r", now=NOW)
        registry.transition_version("game_1", number, "published", OWNER, reason="r", now=NOW)
    registry.point_channel("game_1", "production", second, OWNER, reason="upgrade", now=NOW)
    rolled = registry.point_channel(
        "game_1", "production", first, OWNER, reason="rollback", now=NOW + timedelta(minutes=1)
    )
    assert rolled.current_version == first
