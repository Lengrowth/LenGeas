"""Registry and publishing API contract tests over an authenticated TestClient."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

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


def build_client(clock: Any = None) -> TestClient:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()

    def now() -> datetime:
        return clock() if clock else NOW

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
        clock=now,
    )
    migration = InMemoryMigrationService(registry)
    remote_config = InMemoryRemoteConfigService(
        (
            FieldRule("reward_multiplier", "multiplier", minimum=0.5, maximum=2.0),
            FieldRule("event_enablement", "boolean"),
        )
    )
    app = FastAPI()
    app.include_router(
        create_registry_router(registry, modules, publishing, migration, remote_config, trusted)
    )
    client = TestClient(app)
    holder: dict[str, Any] = {"registry": registry, "modules": modules, "publishing": publishing}
    client.state = holder  # type: ignore[assignment]
    return client


def seed_published_first_version(client: TestClient) -> None:
    registry: Any = client.state["registry"]
    root = "/api/v1/studios/studio-1/games/game_1/definitions"
    draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {"a": 1}})
    assert draft.status_code == 201
    draft_id = draft.json()["draft_id"]
    client.post(f"{root}/drafts/{draft_id}/freeze")
    created = client.post(
        f"{root}/drafts/{draft_id}/versions",
        json={"schema_digest": "a" * 64, "engine_range": "^1.0.0"},
    )
    version = created.json()["version"]
    for target in ("testing", "staging", "published"):
        transition = client.post(f"{root}/{version}/transition/{target}")
        assert transition.status_code == 200
    assert registry.read_channel("game_1", "production").current_version is None


def seed_second_version(client: TestClient) -> int:
    root = "/api/v1/studios/studio-1/games/game_1/definitions"
    draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {"a": 2}})
    draft_id = draft.json()["draft_id"]
    client.post(f"{root}/drafts/{draft_id}/freeze")
    created = client.post(
        f"{root}/drafts/{draft_id}/versions",
        json={"schema_digest": "a" * 64, "engine_range": "^1.0.0"},
    )
    return int(created.json()["version"])


def test_draft_crud_freeze_and_immutability_contract() -> None:
    client = build_client()
    root = "/api/v1/studios/studio-1/games/game_1/definitions"
    draft = client.post(f"{root}/drafts", json={"studio_id": "studio-1", "bundle": {"a": 1}})
    assert draft.status_code == 201
    draft_id = draft.json()["draft_id"]
    patched = client.patch(f"{root}/drafts/{draft_id}", json={"patch": {"b": 2}})
    assert patched.status_code == 200
    frozen = client.post(f"{root}/drafts/{draft_id}/freeze")
    assert frozen.status_code == 200
    assert len(frozen.json()["bundle_digest"]) == 64
    refused = client.patch(f"{root}/drafts/{draft_id}", json={"patch": {"c": 3}})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "draft_frozen"


def test_full_publish_flow_via_api_contract() -> None:
    client = build_client()
    seed_published_first_version(client)
    second = seed_second_version(client)
    operations = "/api/v1/studios/studio-1/games/game_1/publishing/operations"
    created = client.post(
        operations, json={"channel": "production", "version": second, "reason": "upgrade"}
    )
    assert created.status_code == 201
    operation_id = created.json()["operation_id"]
    approved = client.post(f"{operations}/{operation_id}/approve", json={"reason": "ship it"})
    assert approved.status_code == 200
    advanced = client.post(f"{operations}/{operation_id}/advance")
    assert advanced.status_code == 200
    assert advanced.json()["status"] == "succeeded"
    channel = client.get("/api/v1/studios/studio-1/games/game_1/channels/production")
    assert channel.json()["current_version"] == second


def test_unapproved_publish_fails_closed_via_api() -> None:
    client = build_client()
    seed_published_first_version(client)
    second = seed_second_version(client)
    operations = "/api/v1/studios/studio-1/games/game_1/publishing/operations"
    operation_id = client.post(
        operations, json={"channel": "production", "version": second, "reason": "upgrade"}
    ).json()["operation_id"]
    advanced = client.post(f"{operations}/{operation_id}/advance")
    assert advanced.status_code == 200
    assert advanced.json()["status"] == "failed"
    assert advanced.json()["failure_code"] == "approval_missing"


def test_migration_route_reports_blocked_status() -> None:
    client = build_client()
    seed_published_first_version(client)
    migration = client.post(
        "/api/v1/studios/studio-1/games/game_1/players/player-1/migrations",
        json={
            "target_version": 1,
            "current_save_schema": 9,
            "current_engine": "1.0.0",
            "reason": "rollout",
        },
    )
    assert migration.status_code == 201
    assert migration.json()["status"] == "blocked"
    assert migration.json()["detail"] == "save_schema_incompatible"


def test_remote_config_allowlist_via_api() -> None:
    client = build_client()
    base = "/api/v1/studios/studio-1/games/game_1/remote-config"
    denied = client.post(
        base,
        json={
            "field": "formula_operator",
            "value": "subtract",
            "cohort": "all",
            "reason": "tune",
            "approved_by": "owner-1",
            "start_at": NOW.isoformat(),
            "end_at": (NOW + timedelta(hours=1)).isoformat(),
        },
    )
    assert denied.status_code == 422
    assert denied.json()["detail"]["code"] == "field_not_liveops_mutable"
    allowed = client.post(
        base,
        json={
            "field": "reward_multiplier",
            "value": 1.5,
            "cohort": "whales",
            "reason": "weekend",
            "approved_by": "owner-1",
            "start_at": NOW.isoformat(),
            "end_at": (NOW + timedelta(days=1)).isoformat(),
        },
    )
    assert allowed.status_code == 201
    resolved = client.get(f"{base}?cohort=whales")
    assert resolved.json() == {"reward_multiplier": 1.5}


def test_module_publish_and_revoke_contract() -> None:
    client = build_client()
    published = client.post(
        "/api/v1/studios/studio-1/modules",
        json={
            "module_id": "idle_module",
            "version": "1.0.0",
            "digest": "c" * 64,
            "engine_range": "^1.0.0",
            "signature": "sig",
        },
    )
    assert published.status_code == 201
    revoked = client.post(
        "/api/v1/studios/studio-1/modules/idle_module/revoke",
        json={"version": "1.0.0", "reason": "supply chain incident"},
    )
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] is True
    repeat = client.post(
        "/api/v1/studios/studio-1/modules/idle_module/revoke",
        json={"version": "1.0.0", "reason": "again"},
    )
    assert repeat.status_code == 409


def test_unknown_operation_and_version_fail_closed() -> None:
    client = build_client()
    operations = "/api/v1/studios/studio-1/games/game_1/publishing/operations"
    created = client.post(
        operations, json={"channel": "production", "version": 42, "reason": "upgrade"}
    )
    assert created.status_code == 201
    advance = client.post(f"{operations}/{created.json()['operation_id']}/advance")
    assert advance.status_code == 200
    assert advance.json()["failure_code"] == "definition_version_not_found"
    missing = client.post(f"{operations}/ghost-operation/advance")
    assert missing.status_code == 404


def test_unauthenticated_registry_routes_fail_closed() -> None:
    async def unauthenticated() -> tuple[Principal, None]:
        raise RuntimeError("no identity")

    app = FastAPI()
    app.include_router(
        create_registry_router(
            InMemoryDefinitionRegistry(),
            InMemoryModuleRegistry(),
            InMemoryPublishingService(
                InMemoryDefinitionRegistry(),
                InMemoryModuleRegistry(),
                stage_hooks={},
            ),
            InMemoryMigrationService(InMemoryDefinitionRegistry()),
            InMemoryRemoteConfigService(()),
            unauthenticated,
        )
    )
    response = TestClient(app).get("/api/v1/studios/studio-1/games/game_1/channels/production")
    assert response.status_code == 401
