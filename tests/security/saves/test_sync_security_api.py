"""Phase 09 sync security: journal tampering, fraud, and quarantine abuse."""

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
from packages.domain.save_migrations import SaveMigrationRegistry
from packages.domain.saves import InMemorySaveRepository, canonical_state_digest
from packages.domain.sync import InMemorySyncService
from packages.domain.sync_security import InMemoryQuarantineService

DEFINITION = "a" * 64
ENGINE = "1.0.0"
NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
SECRET = "device-secret-1"
SIGNER = make_device_signer(SECRET)
FORGER = make_device_signer("stolen-secret")


class Principal:
    actor_id = "owner-1"
    studio_id = "studio-1"

    class kind:
        value = "account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


def entry(sequence: int, *, signer=SIGNER, action_id: str = "gather") -> JournalEntry:
    result = canonical_state_digest({"gold": sequence})
    base = JournalEntry(
        sequence,
        action_id,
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
        entry_signature(base, signer),
    )


def build_client() -> TestClient:
    repository = InMemorySaveRepository()

    def apply(state: Mapping[str, int], journal: JournalEntry) -> Mapping[str, int]:
        updated = dict(state)
        updated["gold"] = updated.get("gold", 0) + int(journal.payload.get("input", 0))
        return updated

    sync = InMemorySyncService(
        checkpoint_reader=repository.read_checkpoint,
        migration_registry=SaveMigrationRegistry(current_version=1),
        device_verifier=lambda journal: journal.action_id != "forged",
        action_applier=apply,
    )
    quarantine = InMemoryQuarantineService()
    app = FastAPI()
    app.include_router(
        create_sync_router(
            repository,
            sync,
            _offline,
            quarantine,
            SaveMigrationRegistry(current_version=1),
            trusted,
        )
    )
    client = TestClient(app)
    client.state = {"repository": repository, "quarantine": quarantine}  # type: ignore[assignment]
    return client


def _offline(**kwargs: object) -> object:
    from packages.domain.offline_progress import evaluate_offline_progress

    return evaluate_offline_progress(**kwargs)


def seed(client: TestClient) -> str:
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
    return created.json()["checkpoint_id"]


def body_for(checkpoint_id: str, entries) -> dict[str, object]:
    return {
        "checkpoint_id": checkpoint_id,
        "state_version": 1,
        "state_digest": canonical_state_digest({"gold": 0}),
        "device_sequence": 0,
        "journal_blob": base64.b64encode(compress_journal(tuple(entries))).decode(),
        "definition_digest": DEFINITION,
        "engine_version": ENGINE,
        "save_schema_version": 1,
    }


def test_stolen_device_key_cannot_sync() -> None:
    client = build_client()
    checkpoint_id = seed(client)
    forged = entry(1, signer=FORGER, action_id="forged")
    response = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/commit?device_id=device-1",
        json=body_for(checkpoint_id, [forged]),
        headers={"Idempotency-Key": "k"},
    )
    assert response.status_code == 201
    assert any("device_signature_invalid" in code for code in response.json()["rejected_actions"])


def test_altered_result_digest_is_quarantined() -> None:
    client = build_client()
    checkpoint_id = seed(client)
    divergent = entry(1)
    tampered = JournalEntry(
        divergent.sequence,
        divergent.action_id,
        divergent.payload,
        divergent.prior_digest,
        "f" * 64,
        divergent.logical_time,
        divergent.definition_digest,
        divergent.engine_version,
        divergent.seed,
        divergent.device_signature,
    )
    response = client.post(
        "/api/v1/games/game_1/players/player_1/saves/sync/commit?device_id=device-1",
        json=body_for(checkpoint_id, [tampered]),
        headers={"Idempotency-Key": "k"},
    )
    body = response.json()
    assert any("value_divergence" in code for code in body["rejected_actions"])
    assert body["quarantine_reference"]
    assert body["status"] == "quarantined"


def test_quarantine_resolution_requires_a_reason() -> None:
    client = build_client()
    quarantine = client.state["quarantine"]
    record = quarantine.quarantine(
        player_id="player_1", signals=("value_divergence",), disputed_value={"gold": 1}
    )
    empty = client.post(
        f"/api/v1/games/game_1/players/player_1/saves/quarantine/{record.reference}/resolve",
        json={"resolution": ""},
    )
    assert empty.status_code == 422


def test_offline_clock_rollback_returns_zero_credit_and_shift() -> None:
    client = build_client()
    response = client.post(
        "/api/v1/games/game_1/players/player_1/saves/offline-progress?device_id=device-1",
        json={
            "generators": {"gold_per_day": 100},
            "last_active_at": "2026-12-21T12:00:00Z",
            "requested_until": "2026-12-20T12:00:00Z",
        },
    )
    assert response.status_code == 200
    assert response.json()["credited_microseconds"] == 0
    assert response.json()["clock_shift_microseconds"] > 0


def test_offline_definition_cap_above_platform_cap_is_rejected() -> None:
    client = build_client()
    response = client.post(
        "/api/v1/games/game_1/players/player_1/saves/offline-progress?device_id=device-1",
        json={
            "generators": {"gold_per_day": 100},
            "last_active_at": "2026-12-19T12:00:00Z",
            "requested_until": "2026-12-20T12:00:00Z",
            "definition_cap_days": 45,
        },
    )
    assert response.status_code == 422


def test_cross_player_quarantine_listing_is_scoped() -> None:
    client = build_client()
    quarantine = client.state["quarantine"]
    quarantine.quarantine(player_id="player_2", signals=("value_divergence",), disputed_value={})
    listed = client.get("/api/v1/games/game_1/players/player_1/saves/quarantine")
    assert listed.status_code == 200
    assert listed.json()["records"] == []
