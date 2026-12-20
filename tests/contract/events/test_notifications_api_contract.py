"""Notification API contract tests over an authenticated TestClient."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.notifications_api import create_notifications_router
from packages.domain.notifications import (
    DeviceTokenStore,
    InMemoryEmailProvider,
    InMemoryInbox,
    InMemoryPreferenceStore,
    InMemorySendLedger,
    InMemoryTokenCipher,
    NotificationAudit,
    NotificationService,
    TemplateRegistry,
    TemplateVersion,
)

NOW = datetime(2026, 12, 22, 6, 0, 0, tzinfo=UTC)


class Principal:
    actor_id = "service-1"
    studio_id = "studio-1"

    class kind:
        value = "service_account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


def build_client() -> TestClient:
    from cryptography.fernet import Fernet

    templates = TemplateRegistry()
    templates.publish(
        TemplateVersion(
            "daily_reward_ready",
            1,
            "en",
            "Your reward",
            "Collect {amount} coins",
            {"amount": "integer"},
            "transactional",
            reward_action_id="action_claim",
        )
    )
    engine = NotificationService(
        templates,
        InMemoryInbox(),
        {"email": InMemoryEmailProvider()},
        DeviceTokenStore(InMemoryTokenCipher(Fernet.generate_key())),
        InMemorySendLedger(),
        InMemoryPreferenceStore(),
        NotificationAudit(),
        clock=lambda: NOW,
    )
    app = FastAPI()
    app.include_router(
        create_notifications_router(engine, engine._preferences, trusted)  # noqa: SLF001
    )
    client = TestClient(app)
    client.state = {"service": engine}  # type: ignore[assignment]
    return client


def send_payload() -> dict[str, Any]:
    return {
        "template_id": "daily_reward_ready",
        "template_version": 1,
        "variables": {"amount": 10},
        "channels": ["inbox"],
    }


def test_send_contract_delivers_and_replays_identically() -> None:
    client = build_client()
    first = client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        headers={"Idempotency-Key": "send-1"},
        json=send_payload(),
    )
    assert first.status_code == 201
    assert first.json()["status"] == "delivered"
    replay = client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        headers={"Idempotency-Key": "send-1"},
        json=send_payload(),
    )
    assert replay.status_code == 201
    assert replay.json()["status"] == "duplicate"
    assert replay.json()["message_id"] == first.json()["message_id"]


def test_inbox_and_claim_contract() -> None:
    client = build_client()
    client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        headers={"Idempotency-Key": "send-2"},
        json=send_payload(),
    )
    inbox = client.get("/api/v1/games/game_1/players/player-1/notifications/inbox")
    assert inbox.status_code == 200
    message = inbox.json()["messages"][0]
    assert message["reward_action_id"] == "action_claim"
    claim = client.post(
        f"/api/v1/games/game_1/players/player-1/notifications/inbox/{message['message_id']}/claim"
    )
    assert claim.status_code == 200
    assert claim.json()["claimed"] is True
    again = client.post(
        f"/api/v1/games/game_1/players/player-1/notifications/inbox/{message['message_id']}/claim"
    )
    assert again.status_code == 200
    assert again.json()["claimed"] is True
    missing = client.post("/api/v1/games/game_1/players/player-1/notifications/inbox/unknown/claim")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "inbox_message_not_found"


def test_preferences_contract_persists() -> None:
    client = build_client()
    saved = client.put(
        "/api/v1/games/game_1/players/player-1/notifications/preferences",
        json={
            "channel_opt_out": ["email"],
            "quiet_start": "23:00",
            "quiet_end": "07:00",
            "marketing_consent": True,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["channel_opt_out"] == ["email"]
    engine = client.state["service"]  # type: ignore[index]
    preferences = engine._preferences.for_player("player-1")  # noqa: SLF001
    assert preferences.marketing_consent is True
    assert preferences.quiet_start is not None


def test_invalid_send_contract_fails_with_stable_codes() -> None:
    client = build_client()
    unknown_template = client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        headers={"Idempotency-Key": "send-3"},
        json={
            "template_id": "does_not_exist",
            "template_version": 1,
            "variables": {},
            "channels": ["inbox"],
        },
    )
    assert unknown_template.status_code == 422
    assert unknown_template.json()["detail"]["code"] == "template_version_not_found"
    bad_channel = client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        headers={"Idempotency-Key": "send-4"},
        json={
            "template_id": "daily_reward_ready",
            "template_version": 1,
            "variables": {"amount": 1},
            "channels": ["fax"],
        },
    )
    assert bad_channel.status_code == 422
