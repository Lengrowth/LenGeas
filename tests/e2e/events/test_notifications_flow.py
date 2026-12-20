"""E2E: notification send, inbox read, and reward claim through the API."""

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
    InMemoryPushProvider,
    InMemorySendLedger,
    InMemoryTokenCipher,
    InMemoryWebPushProvider,
    NotificationAudit,
    NotificationService,
    TemplateRegistry,
    TemplateVersion,
)

NOW = datetime(2026, 12, 22, 4, 0, 0, tzinfo=UTC)


class Principal:
    actor_id = "service-1"
    studio_id = "studio-1"

    class kind:
        value = "service_account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


def build_client() -> tuple[TestClient, NotificationService]:
    from cryptography.fernet import Fernet

    templates = TemplateRegistry()
    templates.publish(
        TemplateVersion(
            "daily_reward_ready",
            2,
            "en",
            "Your daily reward",
            "Collect {amount} coins now!",
            {"amount": "integer"},
            "transactional",
            reward_action_id="action_claim_daily",
        )
    )
    inbox = InMemoryInbox()
    service = NotificationService(
        templates,
        inbox,
        {
            "email": InMemoryEmailProvider(),
            "push": InMemoryPushProvider(),
            "web_push": InMemoryWebPushProvider(),
        },
        DeviceTokenStore(InMemoryTokenCipher(Fernet.generate_key())),
        InMemorySendLedger(),
        InMemoryPreferenceStore(),
        NotificationAudit(),
        clock=lambda: NOW,
    )
    grants: list[str] = []

    def claim_handler(message: Any, action_id: str) -> None:
        grants.append(action_id)

    app = FastAPI()
    app.include_router(
        create_notifications_router(
            service,
            service._preferences,  # noqa: SLF001 - fixture wiring
            trusted,
            claim_handler=claim_handler,
        )
    )
    client = TestClient(app)
    client.state = {"service": service, "grants": grants}  # type: ignore[assignment]
    return client, service


def test_e2e_send_read_claim_flow() -> None:
    client, service = build_client()
    sent = client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        headers={"Idempotency-Key": "send-e2e-1"},
        json={
            "template_id": "daily_reward_ready",
            "template_version": 2,
            "variables": {"amount": 25},
            "channels": ["inbox"],
        },
    )
    assert sent.status_code == 201
    body = sent.json()
    assert body["status"] == "delivered"
    assert body["channel"] == "inbox"

    # Idempotent replay returns the same outcome without a second message.
    replay = client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        headers={"Idempotency-Key": "send-e2e-1"},
        json={
            "template_id": "daily_reward_ready",
            "template_version": 2,
            "variables": {"amount": 25},
            "channels": ["inbox"],
        },
    )
    assert replay.json()["status"] == "duplicate"
    assert len(service.inbox.messages("player-1")) == 1

    inbox = client.get("/api/v1/games/game_1/players/player-1/notifications/inbox")
    assert inbox.status_code == 200
    message = inbox.json()["messages"][0]
    assert message["title"] == "Your daily reward"
    assert message["reward_action_id"] == "action_claim_daily"

    claimed = client.post(
        f"/api/v1/games/game_1/players/player-1/notifications/inbox/{message['message_id']}/claim"
    )
    assert claimed.status_code == 200
    assert claimed.json()["claimed"] is True
    claimed_again = client.post(
        f"/api/v1/games/game_1/players/player-1/notifications/inbox/{message['message_id']}/claim"
    )
    assert claimed_again.status_code == 200
    assert claimed_again.json()["claimed"] is True
    grants: list[str] = client.state["grants"]  # type: ignore[index]
    assert grants == ["action_claim_daily"]  # economy value granted exactly once

    audit_actions = [entry["action"] for entry in service.audit.entries()]
    assert "send_delivered" in audit_actions
    assert "reward_claimed" in audit_actions
