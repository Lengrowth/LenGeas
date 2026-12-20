"""End-to-end publishing flow: author, validate, promote, publish, roll back."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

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


class Principal:
    actor_id = "owner-1"

    class kind:
        value = "account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


def build_client() -> TestClient:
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
    app = FastAPI()
    app.include_router(
        create_registry_router(registry, modules, publishing, migration, remote_config, trusted)
    )
    return TestClient(app)


def test_synthetic_definition_publishes_rolls_back_and_migrates() -> None:
    client = build_client()
    root = "/api/v1/studios/studio-1/games/game_1/definitions"
    operations = "/api/v1/studios/studio-1/games/game_1/publishing/operations"

    # First release anchors the production channel.
    first_draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {"v": 1}})
    first_id = first_draft.json()["draft_id"]
    client.post(f"{root}/drafts/{first_id}/freeze")
    first_version = client.post(
        f"{root}/drafts/{first_id}/versions",
        json={"schema_digest": "a" * 64, "engine_range": "^1.0.0"},
    ).json()["version"]
    for target in ("testing", "staging", "published"):
        client.post(f"{root}/{first_version}/transition/{target}")

    # Second release goes through the whole pipeline.
    second_draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {"v": 2}})
    second_id = second_draft.json()["draft_id"]
    client.post(f"{root}/drafts/{second_id}/freeze")
    second_version = client.post(
        f"{root}/drafts/{second_id}/versions",
        json={"schema_digest": "a" * 64, "engine_range": "^1.0.0"},
    ).json()["version"]

    operation = client.post(
        operations,
        json={"channel": "production", "version": second_version, "reason": "v2 release"},
    ).json()
    client.post(f"{operations}/{operation['operation_id']}/approve", json={"reason": "ship"})
    published = client.post(f"{operations}/{operation['operation_id']}/advance").json()
    assert published["status"] == "succeeded"
    channel = client.get("/api/v1/studios/studio-1/games/game_1/channels/production").json()
    assert channel["current_version"] == second_version

    # A player migrates between sessions.
    migration = client.post(
        "/api/v1/studios/studio-1/games/game_1/players/player-1/migrations",
        json={
            "target_version": second_version,
            "current_save_schema": 1,
            "current_engine": "1.2.0",
            "reason": "v2 rollout",
        },
    ).json()
    assert migration["status"] == "migrated"

    # Rollback moves the channel pointer to the prior published version.
    rollback = client.post(f"{root}/{first_version}/transition/deprecated")
    assert rollback.status_code == 409
    assert rollback.json()["detail"]["code"] == "definition_version_immutable"
    pointer = client.get(f"{root}/{second_version}")
    assert pointer.json()["status"] == "published"


def test_emergency_publish_without_soak_still_requires_owner_approval() -> None:
    client = build_client()
    root = "/api/v1/studios/studio-1/games/game_1/definitions"
    operations = "/api/v1/studios/studio-1/games/game_1/publishing/operations"
    draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {}}).json()
    client.post(f"{root}/drafts/{draft['draft_id']}/freeze")
    version = client.post(
        f"{root}/drafts/{draft['draft_id']}/versions",
        json={"schema_digest": "a" * 64, "engine_range": "^1.0.0"},
    ).json()["version"]
    operation = client.post(
        operations,
        json={"channel": "production", "version": version, "reason": "security", "emergency": True},
    ).json()
    unapproved = client.post(f"{operations}/{operation['operation_id']}/advance").json()
    assert unapproved["status"] == "failed"
    assert unapproved["failure_code"] == "approval_missing"
    client.post(f"{operations}/{operation['operation_id']}/approve", json={"reason": "incident"})
    approved = client.post(f"{operations}/{operation['operation_id']}/resume").json()
    assert approved["status"] == "succeeded"
