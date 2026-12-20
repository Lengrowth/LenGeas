"""Phase 09 e2e: two-device divergent sync resolving deterministically."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.sync_api import create_sync_router
from packages.domain.journal import (
    JournalEntry,
    compress_journal,
    entry_signature,
    make_device_signer,
)
from packages.domain.save_migrations import MigrationStep, SaveMigrationRegistry
from packages.domain.saves import InMemorySaveRepository, canonical_state_digest
from packages.domain.sync import InMemorySyncService
from packages.domain.sync_security import InMemoryQuarantineService

DEFINITION = "a" * 64
ENGINE = "1.0.0"
NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
SIGNER = make_device_signer("device-secret-1")


class Principal:
    actor_id = "owner-1"
    studio_id = "studio-1"

    class kind:
        value = "account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


def entry(sequence: int) -> JournalEntry:
    result = canonical_state_digest({"gold": sequence})
    base = JournalEntry(
        sequence,
        "gather",
        {"input": 1},
        "p" if sequence == 1 else canonical_state_digest({"gold": sequence - 1}),
        result,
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

    def apply(state: Mapping[str, int], journal: JournalEntry) -> Mapping[str, int]:
        updated = dict(state)
        updated["gold"] = updated.get("gold", 0) + int(journal.payload.get("input", 0))
        return updated

    migrations = SaveMigrationRegistry(current_version=2)
    migrations.register(MigrationStep(1, 2, lambda state: {**state, "migrated": True}, "flag"))
    sync = InMemorySyncService(
        checkpoint_reader=repository.read_checkpoint,
        migration_registry=migrations,
        device_verifier=lambda journal: True,
        action_applier=apply,
    )
    app = FastAPI()
    app.include_router(
        create_sync_router(
            repository,
            sync,
            _offline,
            InMemoryQuarantineService(),
            migrations,
            trusted,
        )
    )
    return TestClient(app)


def _offline(**kwargs: object) -> object:
    from packages.domain.offline_progress import evaluate_offline_progress

    return evaluate_offline_progress(**kwargs)


def body_for(checkpoint_id: str, entries, *, device_sequence: int = 0) -> dict[str, object]:
    return {
        "checkpoint_id": checkpoint_id,
        "state_version": 1,
        "state_digest": canonical_state_digest({"gold": 0}),
        "device_sequence": device_sequence,
        "journal_blob": base64.b64encode(compress_journal(tuple(entries))).decode(),
        "definition_digest": DEFINITION,
        "engine_version": ENGINE,
        "save_schema_version": 1,
    }


def test_two_devices_diverge_then_resolve_deterministically() -> None:
    client = build_client()
    created = client.post(
        "/api/v1/games/game_1/players/player_1/saves/checkpoints?device_id=device-1",
        json={
            "game_version": 1,
            "definition_digest": DEFINITION,
            "engine_version": ENGINE,
            "save_schema_version": 1,
            "module_state_versions": {},
            "state_version": 1,
            "state": {"gold": 0},
            "logical_last_active_at": NOW.isoformat().replace("+00:00", "Z"),
        },
    )
    checkpoint_id = created.json()["checkpoint_id"]

    first = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/commit?device_id=device-1",
        json=body_for(checkpoint_id, [entry(1)]),
        headers={"Idempotency-Key": "device-1-sync"},
    )
    second = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/commit?device_id=device-2",
        json=body_for(checkpoint_id, [entry(1)]),
        headers={"Idempotency-Key": "device-2-sync"},
    )
    assert first.json()["accepted_sequence"] == 1
    assert second.json()["accepted_sequence"] == 1
    assert first.json()["state_digest"] == second.json()["state_digest"]


def test_migration_requirement_is_reported_in_sync_response() -> None:
    client = build_client()
    created = client.post(
        "/api/v1/games/game_1/players/player_1/saves/checkpoints?device_id=device-1",
        json={
            "game_version": 1,
            "definition_digest": DEFINITION,
            "engine_version": ENGINE,
            "save_schema_version": 1,
            "module_state_versions": {},
            "state_version": 1,
            "state": {"gold": 0},
            "logical_last_active_at": NOW.isoformat().replace("+00:00", "Z"),
        },
    )
    checkpoint_id = created.json()["checkpoint_id"]
    response = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/preview?device_id=device-1",
        json=body_for(checkpoint_id, []),
    )
    assert response.json()["migration_required"] is True


def test_idempotent_commit_returns_identical_response() -> None:
    client = build_client()
    created = client.post(
        "/api/v1/games/game_1/players/player_1/saves/checkpoints?device_id=device-1",
        json={
            "game_version": 1,
            "definition_digest": DEFINITION,
            "engine_version": ENGINE,
            "save_schema_version": 1,
            "module_state_versions": {},
            "state_version": 1,
            "state": {"gold": 0},
            "logical_last_active_at": NOW.isoformat().replace("+00:00", "Z"),
        },
    )
    checkpoint_id = created.json()["checkpoint_id"]
    first = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/commit?device_id=device-1",
        json=body_for(checkpoint_id, [entry(1)]),
        headers={"Idempotency-Key": "same-key"},
    )
    second = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/commit?device_id=device-1",
        json=body_for(checkpoint_id, [entry(1)]),
        headers={"Idempotency-Key": "same-key"},
    )
    assert first.json() == second.json()
