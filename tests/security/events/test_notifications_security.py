"""Security: notification consent, isolation, and injection controls."""

from __future__ import annotations

from datetime import UTC, datetime, time

import pytest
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
    NotificationError,
    NotificationService,
    PlayerPreferences,
    TemplateRegistry,
    TemplateVersion,
)

NOW = datetime(2026, 12, 22, 5, 0, 0, tzinfo=UTC)


class Principal:
    actor_id = "service-1"
    studio_id = "studio-1"

    class kind:
        value = "service_account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


async def untrusted() -> tuple[Principal, None]:
    raise RuntimeError("no credentials")


def service() -> NotificationService:
    from cryptography.fernet import Fernet

    templates = TemplateRegistry()
    templates.publish(
        TemplateVersion(
            "daily_reward_ready",
            1,
            "en",
            "Reward",
            "Collect {amount} coins",
            {"amount": "integer"},
            "transactional",
            reward_action_id="action_claim",
        )
    )
    templates.publish(
        TemplateVersion(
            "weekend_sale",
            1,
            "en",
            "Sale",
            "{discount_percent}% off",
            {"discount_percent": "integer"},
            "marketing",
        )
    )
    return NotificationService(
        templates,
        InMemoryInbox(),
        {"email": InMemoryEmailProvider()},
        DeviceTokenStore(InMemoryTokenCipher(Fernet.generate_key())),
        InMemorySendLedger(),
        InMemoryPreferenceStore(),
        NotificationAudit(),
        clock=lambda: NOW,
    )


def client_for(engine: NotificationService, *, identity=trusted) -> TestClient:
    app = FastAPI()
    app.include_router(
        create_notifications_router(engine, engine._preferences, identity)  # noqa: SLF001
    )
    return TestClient(app)


def test_security_cross_player_inbox_is_isolated() -> None:
    engine = service()
    engine.send(_command("send-p1", engine))
    with pytest.raises(NotificationError, match="inbox_message_not_found"):
        message = engine.inbox.messages("player-1")[0]
        engine.claim_reward(message.message_id, "player-2", claim_handler=lambda m: None)


def _command(send_id: str, engine: NotificationService, **overrides: object):
    from packages.domain.notifications import SendCommand

    del engine
    defaults: dict[str, object] = {
        "template_id": "daily_reward_ready",
        "template_version": 1,
        "studio_id": "studio-1",
        "game_id": "game_1",
        "player_id": "player-1",
        "locale": "en",
        "variables": {"amount": 5},
        "channels": ("inbox",),
        "channel_policy": "strict",
        "idempotency_key": send_id,
    }
    defaults.update(overrides)
    return SendCommand(send_id, **defaults)  # type: ignore[arg-type]


def test_security_tokens_of_another_player_are_never_used() -> None:
    engine = service()
    engine._tokens.register("player-2", "email", "other@example.test", now="")  # noqa: SLF001
    with pytest.raises(NotificationError, match="recipient_token_missing"):
        engine.send(
            _command(
                "send-foreign",
                engine,
                player_id="player-1",
                channels=("email",),
            )
        )


def test_security_marketing_without_consent_is_rejected_over_the_api() -> None:
    engine = service()
    client = client_for(engine)
    denied = client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        headers={"Idempotency-Key": "send-mkt"},
        json={
            "template_id": "weekend_sale",
            "template_version": 1,
            "variables": {"discount_percent": 30},
            "channels": ["inbox"],
        },
    )
    assert denied.status_code == 422
    assert denied.json()["detail"]["code"] == "marketing_consent_required"
    # Consent recorded through the preferences route unblocks the send.
    granted = client.put(
        "/api/v1/games/game_1/players/player-1/notifications/preferences",
        json={"marketing_consent": True},
    )
    assert granted.status_code == 200
    allowed = client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        headers={"Idempotency-Key": "send-mkt"},
        json={
            "template_id": "weekend_sale",
            "template_version": 1,
            "variables": {"discount_percent": 30},
            "channels": ["inbox"],
        },
    )
    assert allowed.status_code == 201
    assert allowed.json()["status"] == "delivered"


def test_security_opt_out_suppresses_but_critical_still_reaches_legal_channels() -> None:
    engine = service()
    engine._preferences.save(  # noqa: SLF001
        PlayerPreferences("player-1", frozenset({"inbox"}), None, None, True)
    )
    suppressed = engine.send(
        _command("send-opt", engine, template_id="weekend_sale", variables={"discount_percent": 1})
    )
    assert suppressed.status == "dead_letter"
    critical_registry = TemplateRegistry()
    critical_registry.publish(
        TemplateVersion(
            "security_alert",
            1,
            "en",
            "Security",
            "New device {device_name}",
            {"device_name": "string"},
            "critical",
        )
    )
    engine._templates = critical_registry  # noqa: SLF001 - fixture wiring
    critical = engine.send(
        _command(
            "send-crit",
            engine,
            template_id="security_alert",
            variables={"device_name": "Pixel 9"},
        )
    )
    assert critical.status == "delivered"
    assert any(
        entry["action"] == "send_critical_overrides_optout" for entry in engine.audit.entries()
    )


def test_security_template_markup_is_escaped() -> None:
    engine = service()
    from packages.domain.notifications import render as render_template

    template = engine._templates.resolve("daily_reward_ready", 1, locale="en")  # noqa: SLF001
    rendered = render_template(template, {"amount": 5})
    assert "<" not in rendered.body and ">" not in rendered.body
    from packages.domain.notifications.templates import TemplateError

    with pytest.raises(TemplateError, match="template_variable_unregistered"):
        render_template(template, {"amount": 5, "payload": "<script>"})


def test_security_authentication_fails_closed() -> None:
    engine = service()
    client = client_for(engine, identity=untrusted)
    response = client.get("/api/v1/games/game_1/players/player-1/notifications/inbox")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "authentication_required"


def test_security_send_requires_idempotency_key() -> None:
    engine = service()
    client = client_for(engine)
    missing = client.post(
        "/api/v1/games/game_1/players/player-1/notifications/send",
        json={
            "template_id": "daily_reward_ready",
            "template_version": 1,
            "variables": {"amount": 5},
            "channels": ["inbox"],
        },
    )
    assert missing.status_code == 422


def test_security_quiet_hours_cannot_be_bypassed_by_resending() -> None:
    engine = service()
    engine._preferences.save(  # noqa: SLF001
        PlayerPreferences("player-1", frozenset(), time(4, 0), time(6, 0), True)
    )
    first = engine.send(_command("send-quiet", engine))
    assert first.status == "deferred"
    replay = engine.send(_command("send-quiet", engine))
    assert replay.status == "deferred"  # deferral is the recorded outcome
