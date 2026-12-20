"""Phase 09 sync API contract tests over an authenticated TestClient."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.sync_api import create_sync_router
from packages.domain.journal import (
    JournalEntry,
    compress_journal,
    entry_signature,
    make_device_signer,
)
from packages.domain.save_migrations import SaveMigrationRegistry
from packages.domain.saves import InMemorySaveRepository, canonical_state_digest
from packages.domain.sync import InMemorySyncService
from packages.domain.sync_security import InMemoryQuarantineService

DEFINITION = "a" * 64
ENGINE = "1.0.0"
NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
SECRET = "device-secret-1"
SIGNER = make_device_signer(SECRET)


class Principal:
    actor_id = "owner-1"
    studio_id = "studio-1"

    class kind:
        value = "account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


def journal_entry(sequence: int, *, result_state: dict[str, int] | None = None) -> JournalEntry:
    state_after = result_state if result_state is not None else {"gold": sequence}
    digest = canonical_state_digest(state_after)
    base = JournalEntry(
        sequence,
        "gather",
        {"input": 1},
        "p" if sequence == 1 else canonical_state_digest({"gold": sequence - 1}),
        digest,
        NOW.isoformat().replace("+00:00", "Z"),
        DEFINITION,
        ENGINE,
        sequence,
    )
    return JournalEntry(
        base.sequence,
        base.action_id,
        base.payload,
        base.prior_digest,
        base.result_digest,
        base.logical_time,
        base.definition_digest,
        base.engine_version,
        base.seed,
        entry_signature(base, SIGNER),
    )


def build_client() -> TestClient:
    repository = InMemorySaveRepository()
    migrations = SaveMigrationRegistry(current_version=1)
    del migrations

    def apply(state: Mapping[str, Any], entry: JournalEntry) -> Mapping[str, Any]:
        updated = dict(state)
        updated["gold"] = updated.get("gold", 0) + int(entry.payload.get("input", 0))
        return updated

    sync = InMemorySyncService(
        checkpoint_reader=repository.read_checkpoint,
        migration_registry=SaveMigrationRegistry(current_version=1),
        device_verifier=lambda entry: entry.action_id != "forged",
        action_applier=apply,
    )
    quarantine = InMemoryQuarantineService()
    offline = _offline
    registry = SaveMigrationRegistry(current_version=1)
    del registry

    app = FastAPI()
    app.include_router(
        create_sync_router(
            repository,
            sync,
            offline,
            quarantine,
            SaveMigrationRegistry(current_version=1),
            trusted,
        )
    )
    client = TestClient(app)
    client.state = {"repository": repository, "quarantine": quarantine}  # type: ignore[assignment]
    return client


def _offline(**kwargs: Any) -> Any:
    from packages.domain.offline_progress import evaluate_offline_progress

    return evaluate_offline_progress(**kwargs)


def seed_checkpoint(client: TestClient) -> str:
    created = client.post(
        "/api/v1/games/game_1/players/player_1/saves/checkpoints?device_id=device-1",
        json={
            "game_version": 1,
            "definition_digest": DEFINITION,
            "engine_version": ENGINE,
            "save_schema_version": 1,
            "module_state_versions": {"core": 1},
            "state_version": 1,
            "state": {"gold": 0},
            "logical_last_active_at": NOW.isoformat().replace("+00:00", "Z"),
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["checkpoint_id"]


def sync_body(checkpoint_id: str, entries, *, digest: str | None = None) -> dict[str, Any]:
    return {
        "checkpoint_id": checkpoint_id,
        "state_version": 1,
        "state_digest": digest or canonical_state_digest({"gold": 0}),
        "device_sequence": 0,
        "journal_blob": base64.b64encode(compress_journal(tuple(entries))).decode(),
        "definition_digest": DEFINITION,
        "engine_version": ENGINE,
        "save_schema_version": 1,
    }


def test_checkpoint_create_and_read_contract() -> None:
    client = build_client()
    checkpoint_id = seed_checkpoint(client)
    read = client.get(f"/api/v1/games/game_1/players/player_1/saves/checkpoints/{checkpoint_id}")
    assert read.status_code == 200
    assert read.json()["state_digest"] == canonical_state_digest({"gold": 0})


def test_preview_does_not_create_checkpoints() -> None:
    client = build_client()
    checkpoint_id = seed_checkpoint(client)
    preview = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/preview?device_id=device-1",
        json=sync_body(checkpoint_id, [journal_entry(1)]),
    )
    assert preview.status_code == 200
    assert preview.json()["rejected_actions"] == []
    current = client.state["repository"].current_checkpoint("studio-1", "game_1", "player_1")
    assert current is not None
    assert current.checkpoint_id == checkpoint_id


def test_commit_returns_sync_response_contract() -> None:
    client = build_client()
    checkpoint_id = seed_checkpoint(client)
    committed = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/commit?device_id=device-1",
        json=sync_body(checkpoint_id, [journal_entry(1)]),
        headers={"Idempotency-Key": "sync-1"},
    )
    assert committed.status_code == 201, committed.text
    body = committed.json()
    assert set(body) >= {
        "accepted_sequence",
        "checkpoint_id",
        "state_version",
        "state_digest",
        "rejected_actions",
        "migration_required",
        "quarantine_reference",
        "support_reference",
        "server_time",
        "status",
    }
    assert body["accepted_sequence"] == 1


def test_commit_requires_idempotency_key() -> None:
    client = build_client()
    checkpoint_id = seed_checkpoint(client)
    missing = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/commit?device_id=device-1",
        json=sync_body(checkpoint_id, []),
    )
    assert missing.status_code == 422


def test_stale_checkpoint_digest_fails_closed() -> None:
    client = build_client()
    checkpoint_id = seed_checkpoint(client)
    stale = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/preview?device_id=device-1",
        json=sync_body(checkpoint_id, [], digest="0" * 64),
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "state_digest_mismatch"


def test_offline_progress_endpoint_returns_receipt() -> None:
    client = build_client()
    response = client.post(
        "/api/v1/games/game_1/players/player_1/saves/offline-progress?device_id=device-1",
        json={
            "generators": {"gold_per_day": 24},
            "last_active_at": "2026-12-18T12:00:00Z",
            "requested_until": "2026-12-20T12:00:00Z",
        },
    )
    assert response.status_code == 200
    assert response.json()["generated"] == {"gold_per_day": 48}
    assert len(response.json()["receipt_digest"]) == 64


def test_quarantine_routes_list_and_resolve() -> None:
    client = build_client()
    client.state["quarantine"].quarantine(
        player_id="player_1",
        signals=("value_divergence",),
        disputed_value={"gold": 100},
    )
    listed = client.get("/api/v1/games/game_1/players/player_1/saves/quarantine")
    assert listed.status_code == 200
    reference = listed.json()["records"][0]["reference"]
    resolved = client.post(
        f"/api/v1/games/game_1/players/player_1/saves/quarantine/{reference}/resolve",
        json={"resolution": "compensated via audit"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"


def test_unauthenticated_sync_routes_fail_closed() -> None:
    async def unauthenticated() -> tuple[Any, Any]:
        raise RuntimeError("no identity")

    app = FastAPI()
    app.include_router(
        create_sync_router(
            InMemorySaveRepository(),
            object(),
            object(),
            InMemoryQuarantineService(),
            SaveMigrationRegistry(current_version=1),
            unauthenticated,
        )
    )
    response = TestClient(app).get("/api/v1/games/game_1/players/player_1/saves/quarantine")
    assert response.status_code == 401
