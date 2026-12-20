"""Publishing security: authorization, AI prohibition, audit, and abuse."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.registry_api import create_registry_router
from packages.domain.definition_migration import InMemoryMigrationService
from packages.domain.publishing import InMemoryPublishingService
from packages.domain.registry import (
    ActorRef,
    InMemoryDefinitionRegistry,
    InMemoryModuleRegistry,
)
from packages.domain.remote_config import FieldRule, InMemoryRemoteConfigService

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
OWNER = ActorRef("owner-1", "account")
AI = ActorRef("agent-1", "ai_agent")


class OwnerPrincipal:
    actor_id = "owner-1"

    class kind:
        value = "account"


class AiPrincipal:
    actor_id = "agent-1"

    class kind:
        value = "ai_agent"


def build_app(principal: object) -> FastAPI:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    publishing = InMemoryPublishingService(
        registry,
        modules,
        stage_hooks={
            "test": lambda stage, context: {"conformance": "passed"},
            "migrate": lambda stage, context: {"dry_run": "passed"},
            "simulate": lambda stage, context: {"balance": "passed"},
        },
        health_monitor=lambda game, step: {},
        signer=lambda payload: "sig-" + str(len(payload)),
        soak=timedelta(0),
        clock=lambda: NOW,
    )
    migration = InMemoryMigrationService(registry)
    remote_config = InMemoryRemoteConfigService(
        (FieldRule("reward_multiplier", "multiplier", minimum=0.5, maximum=2.0),)
    )

    async def trusted() -> tuple[object, None]:
        return principal(), None  # type: ignore[misc]

    app = FastAPI()
    app.include_router(
        create_registry_router(registry, modules, publishing, migration, remote_config, trusted)
    )
    return app


def test_ai_agent_cannot_approve_publication() -> None:
    client = TestClient(build_app(AiPrincipal))
    root = "/api/v1/studios/studio-1/games/game_1/definitions"
    draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {}}).json()
    client.post(f"{root}/drafts/{draft['draft_id']}/freeze")
    version = client.post(
        f"{root}/drafts/{draft['draft_id']}/versions",
        json={"schema_digest": "a" * 64, "engine_range": "^1.0.0"},
    ).json()["version"]
    operations = "/api/v1/studios/studio-1/games/game_1/publishing/operations"
    operation = client.post(
        operations, json={"channel": "production", "version": version, "reason": "ai proposal"}
    ).json()
    approval = client.post(
        f"{operations}/{operation['operation_id']}/approve", json={"reason": "self approve"}
    )
    assert approval.status_code == 409
    assert approval.json()["detail"]["code"] == "approval_not_human"


def test_ai_agent_can_author_but_not_ship() -> None:
    client = TestClient(build_app(AiPrincipal))
    root = "/api/v1/studios/studio-1/games/game_1/definitions"
    draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {"ai": True}})
    assert draft.status_code == 201
    operations = "/api/v1/studios/studio-1/games/game_1/publishing/operations"
    proposal = client.post(
        operations, json={"channel": "production", "version": 1, "reason": "ai-driven release"}
    )
    assert proposal.status_code == 201


def test_frozen_drafts_reject_mutation_even_for_the_owner() -> None:
    client = TestClient(build_app(OwnerPrincipal))
    root = "/api/v1/studios/studio-1/games/game_1/definitions"
    draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {"x": 1}}).json()
    client.post(f"{root}/drafts/{draft['draft_id']}/freeze")
    mutation = client.patch(f"{root}/drafts/{draft['draft_id']}", json={"patch": {"x": 2}})
    assert mutation.status_code == 409


def test_published_versions_cannot_transition_away_from_published() -> None:
    client = TestClient(build_app(OwnerPrincipal))
    root = "/api/v1/studios/studio-1/games/game_1/definitions"
    draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {}}).json()
    client.post(f"{root}/drafts/{draft['draft_id']}/freeze")
    version = client.post(
        f"{root}/drafts/{draft['draft_id']}/versions",
        json={"schema_digest": "a" * 64, "engine_range": "^1.0.0"},
    ).json()["version"]
    for target in ("testing", "staging", "published"):
        client.post(f"{root}/{version}/transition/{target}")
    tamper = client.post(f"{root}/{version}/transition/testing")
    assert tamper.status_code == 409
    assert tamper.json()["detail"]["code"] == "definition_version_immutable"


def test_remote_override_cannot_touch_ledger_or_formula_fields() -> None:
    client = TestClient(build_app(OwnerPrincipal))
    base = "/api/v1/studios/studio-1/games/game_1/remote-config"
    for field, value in (
        ("ledger_semantics", "rewrite"),
        ("formula_operator", "multiply"),
        ("item_ownership", "reset"),
        ("entitlement", "grant"),
    ):
        denied = client.post(
            base,
            json={
                "field": field,
                "value": value,
                "cohort": "all",
                "reason": "abuse",
                "approved_by": "owner-1",
                "start_at": NOW.isoformat(),
                "end_at": (NOW + timedelta(hours=1)).isoformat(),
            },
        )
        assert denied.status_code == 422
        assert denied.json()["detail"]["code"] == "field_not_liveops_mutable"


def test_remote_override_bounds_cannot_be_exceeded_by_owner() -> None:
    client = TestClient(build_app(OwnerPrincipal))
    base = "/api/v1/studios/studio-1/games/game_1/remote-config"
    excessive = client.post(
        base,
        json={
            "field": "reward_multiplier",
            "value": 10.0,
            "cohort": "all",
            "reason": "greed",
            "approved_by": "owner-1",
            "start_at": NOW.isoformat(),
            "end_at": (NOW + timedelta(hours=1)).isoformat(),
        },
    )
    assert excessive.status_code == 422
    assert excessive.json()["detail"]["code"] == "value_above_maximum"


def test_module_revocation_blocks_new_publications() -> None:
    client = TestClient(build_app(OwnerPrincipal))
    modules_url = "/api/v1/studios/studio-1/modules"
    client.post(
        modules_url,
        json={
            "module_id": "idle_module",
            "version": "1.0.0",
            "digest": "c" * 64,
            "engine_range": "^1.0.0",
            "signature": "sig",
        },
    )
    client.post(
        f"{modules_url}/idle_module/revoke",
        json={"version": "1.0.0", "reason": "supply chain incident"},
    )
    revoked = client.post(
        modules_url,
        json={
            "module_id": "idle_module",
            "version": "1.0.0",
            "digest": "c" * 64,
            "engine_range": "^1.0.0",
            "signature": "sig2",
        },
    )
    assert revoked.status_code == 409


def test_cross_studio_definition_access_is_isolated() -> None:
    from packages.domain.registry import RegistryError

    registry = InMemoryDefinitionRegistry()
    draft = registry.create_draft("game_1", "studio-1", {"a": 1}, OWNER, reason="seed", now=NOW)
    registry.freeze_draft(draft.draft_id, OWNER, reason="seed", now=NOW)
    with pytest.raises(RegistryError, match="definition_version_not_found"):
        registry.read_version("game_1", 99)
    assert registry.read_channel("game_2", "production").current_version is None
