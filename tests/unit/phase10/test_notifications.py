"""Phase 10 notification service unit tests."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest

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
    NotificationError,
    NotificationService,
    PlayerPreferences,
    SendCommand,
    TemplateRegistry,
    TemplateVersion,
    render,
)

NOW = datetime(2026, 12, 22, 2, 0, 0, tzinfo=UTC)
CIPHER_SECRET = b"x" * 44


def _cipher() -> InMemoryTokenCipher:
    from cryptography.fernet import Fernet

    return InMemoryTokenCipher(Fernet.generate_key())


def templates() -> TemplateRegistry:
    registry = TemplateRegistry()
    registry.publish(
        TemplateVersion(
            "daily_reward_ready",
            1,
            "en",
            "Your reward is ready",
            "Collect {amount} coins in game {game_name}!",
            {"amount": "integer", "game_name": "string"},
            "transactional",
            reward_action_id="action_claim_daily",
        )
    )
    registry.publish(
        TemplateVersion(
            "security_alert",
            1,
            "en",
            "Security notice",
            "A new device signed in: {device_name}",
            {"device_name": "string"},
            "critical",
        )
    )
    registry.publish(
        TemplateVersion(
            "weekend_sale",
            1,
            "en",
            "Weekend sale",
            "Enjoy {discount_percent}% off this weekend!",
            {"discount_percent": "integer"},
            "marketing",
        )
    )
    return registry


def service(
    *,
    email: InMemoryEmailProvider | None = None,
    push: InMemoryPushProvider | None = None,
    web: InMemoryWebPushProvider | None = None,
    preference_store: InMemoryPreferenceStore | None = None,
    now: datetime = NOW,
    cipher: InMemoryTokenCipher | None = None,
) -> tuple[NotificationService, DeviceTokenStore, InMemoryPreferenceStore, dict[str, object]]:
    token_store = DeviceTokenStore(cipher or _cipher())
    inbox = InMemoryInbox()
    ledger = InMemorySendLedger()
    audit = NotificationAudit()
    store = preference_store or InMemoryPreferenceStore()
    email_provider = email or InMemoryEmailProvider()
    push_provider = push or InMemoryPushProvider()
    web_provider = web or InMemoryWebPushProvider()
    engine = NotificationService(
        templates(),
        inbox,
        {"email": email_provider, "push": push_provider, "web_push": web_provider},
        token_store,
        ledger,
        store,
        audit,
        clock=lambda: now,
    )
    return engine, token_store, store, {"inbox": inbox, "ledger": ledger, "audit": audit}


def command(
    send_id: str = "send-1",
    *,
    template: str = "daily_reward_ready",
    channels: tuple[str, ...] = ("inbox",),
    policy: str = "strict",
    variables: dict[str, object] | None = None,
    scheduled_at: datetime | None = None,
) -> SendCommand:
    return SendCommand(
        send_id,
        template,
        1,
        "studio-1",
        "game_1",
        "player-1",
        "en",
        variables if variables is not None else {"amount": 10, "game_name": "Merge Farm"},
        channels,
        policy,
        send_id,
        scheduled_at,
    )


def test_positive_template_render_escapes_markup_and_validates_types() -> None:
    registry = templates()
    template = registry.resolve("daily_reward_ready", 1, locale="en")
    rendered = render(template, {"amount": 10, "game_name": "<b>Farm</b>"})
    assert rendered.title == "Your reward is ready"
    assert "&lt;b&gt;Farm&lt;/b&gt;" in rendered.body
    assert rendered.reward_action_id == "action_claim_daily"
    with pytest.raises(Exception, match="template_variable_missing"):
        render(template, {"amount": 10})
    with pytest.raises(Exception, match="template_variable_type_mismatch"):
        render(template, {"amount": "many", "game_name": "x"})
    with pytest.raises(Exception, match="template_variable_unregistered"):
        render(template, {"amount": 1, "game_name": "x", "extra": 1})


def test_positive_template_versions_are_immutable_and_locale_fallback() -> None:
    registry = templates()
    registry.publish(
        TemplateVersion(
            "daily_reward_ready",
            1,
            "de",
            "Belohnung",
            "{amount}",
            {"amount": "integer"},
            "transactional",
        )
    )
    german = registry.resolve("daily_reward_ready", 1, locale="de")
    assert german.title == "Belohnung"
    fallback = registry.resolve("daily_reward_ready", 1, locale="fr")
    assert fallback.title == "Your reward is ready"
    with pytest.raises(Exception, match="template_version_not_found"):
        registry.resolve("daily_reward_ready", 99, locale="en")
    with pytest.raises(Exception, match="template_id_invalid"):
        TemplateVersion("", 1, "en", "t", "b", {}, "transactional")
    with pytest.raises(Exception, match="template_class_invalid"):
        TemplateVersion("x", 1, "en", "t", "b", {}, "social")
    with pytest.raises(Exception, match="template_variable_unregistered"):
        TemplateVersion("x", 1, "en", "t", "{unknown}", {}, "transactional")


def test_positive_inbox_send_delivers_and_dedupes() -> None:
    engine, _, _, parts = service()
    first = engine.send(command())
    assert first.status == "delivered"
    assert first.channel == "inbox"
    inbox = parts["inbox"]
    assert hasattr(inbox, "messages")
    messages = inbox.messages("player-1")  # type: ignore[attr-defined]
    assert len(messages) == 1
    duplicate = engine.send(command())
    assert duplicate.status == "duplicate"


def test_positive_preferences_opt_out_and_critical_override() -> None:
    preference_store = InMemoryPreferenceStore()
    preference_store.save(
        PlayerPreferences("player-1", frozenset({"inbox", "email"}), None, None, False)
    )
    engine, _, store, parts = service(preference_store=preference_store)
    outcome = engine.send(command(channels=("inbox",)))
    assert outcome.status == "dead_letter"  # opted out everywhere it could go
    audit = parts["audit"]
    actions = [entry["action"] for entry in audit.entries()]
    assert "send_suppressed" in actions
    # Critical security ignores the marketing opt-out (legal channel rules).
    critical = engine.send(
        command(
            "send-critical",
            template="security_alert",
            channels=("inbox",),
            variables={"device_name": "Pixel 9"},
        )
    )
    assert critical.status == "delivered"
    assert any(entry["action"] == "send_critical_overrides_optout" for entry in audit.entries())
    del store


def test_positive_marketing_requires_recorded_consent() -> None:
    engine, _, _, _ = service()
    with pytest.raises(NotificationError, match="marketing_consent_required"):
        engine.send(
            command(
                "send-sale",
                template="weekend_sale",
                variables={"discount_percent": 20},
            )
        )
    engine._preferences.save(  # noqa: SLF001 - fixture wiring
        PlayerPreferences("player-1", frozenset(), None, None, True)
    )
    outcome = engine.send(
        command("send-sale", template="weekend_sale", variables={"discount_percent": 20})
    )
    assert outcome.status == "delivered"


def test_positive_quiet_hours_defer_sends() -> None:
    preference_store = InMemoryPreferenceStore()
    preference_store.save(PlayerPreferences("player-1", frozenset(), time(1, 0), time(6, 0), False))
    engine, _, _, _ = service(preference_store=preference_store, now=NOW)
    outcome = engine.send(command())
    assert outcome.status == "deferred"
    # Outside the quiet window the send delivers.
    afternoon = NOW.replace(hour=14)
    engine_afternoon, _, _, _ = service(preference_store=preference_store, now=afternoon)
    delivered = engine_afternoon.send(command())
    assert delivered.status == "delivered"


def test_positive_frequency_caps_suppress_beyond_the_window() -> None:
    engine, _, _, parts = service()
    from packages.domain.notifications.service import NotificationService as Service

    capped = Service(
        templates(),
        parts["inbox"],  # type: ignore[arg-type]
        {"email": InMemoryEmailProvider()},
        DeviceTokenStore(_cipher()),
        parts["ledger"],  # type: ignore[arg-type]
        InMemoryPreferenceStore(),
        parts["audit"],  # type: ignore[arg-type]
        clock=lambda: NOW,
        cap_window=timedelta(hours=1),
        cap_per_window=2,
    )
    capped._tokens.register("player-1", "email", "player@example.test", now="")  # noqa: SLF001
    for index in range(2):
        outcome = capped.send(command(f"send-cap-{index}", channels=("email",), policy="failover"))
        assert outcome.status == "delivered"
    third = capped.send(command("send-cap-3", channels=("email",), policy="failover"))
    assert third.status == "dead_letter"
    audit_actions = [entry["action"] for entry in capped._audit.entries()]  # noqa: SLF001
    assert "send_suppressed" in audit_actions
    del engine


def test_positive_reward_claim_is_idempotent() -> None:
    engine, _, _, parts = service()
    engine.send(command())
    inbox = parts["inbox"]
    message = inbox.messages("player-1")[0]  # type: ignore[attr-defined]
    grants: list[str] = []

    def claim_handler(msg: object) -> None:
        from packages.domain.notifications import InboxMessage

        assert isinstance(msg, InboxMessage)
        grants.append(str(msg.reward_action_id))

    claimed = engine.claim_reward(message.message_id, "player-1", claim_handler=claim_handler)
    assert claimed.claimed_at is not None
    again = engine.claim_reward(message.message_id, "player-1", claim_handler=claim_handler)
    assert again.claimed_at == claimed.claimed_at
    assert grants == ["action_claim_daily"]  # economy value granted exactly once
    with pytest.raises(NotificationError, match="inbox_message_not_found"):
        engine.claim_reward("missing", "player-1", claim_handler=claim_handler)
    with pytest.raises(NotificationError, match="inbox_message_not_found"):
        engine.claim_reward(message.message_id, "player-2", claim_handler=claim_handler)


def test_positive_token_lifecycle_rotation_and_deletion_cleanup() -> None:
    token_store = DeviceTokenStore(_cipher())
    token = token_store.register("player-1", "push", "apns-token-1", now="t0")
    assert token_store.active("player-1", "push") == (token,)
    rotated = token_store.rotate("player-1", "push", token.fingerprint, "apns-token-2", now="t1")
    assert token_store.active("player-1", "push") == (rotated,)
    token_store.register("player-1", "web_push", "sub-1", now="t2")
    retired = token_store.retire_all_for_player("player-1", reason="account_deleted", now="t3")
    assert retired == 2
    assert token_store.active("player-1", "push") == ()
    with pytest.raises(Exception, match="token_not_found"):
        token_store.retire("missing", reason="x", now="t4")


def test_positive_provider_receipts_are_recorded() -> None:
    engine, _, _, parts = service()
    engine._tokens.register("player-1", "email", "player@example.test", now="")  # noqa: SLF001
    outcome = engine.send(command("send-email", channels=("email",), policy="failover"))
    assert outcome.status == "delivered"
    ledger = parts["ledger"]
    attempts = ledger.attempts("send-email")  # type: ignore[attr-defined]
    assert attempts[-1].status == "delivered"
    assert attempts[-1].receipt is not None
    assert attempts[-1].receipt.provider == "resend"
    audit = [entry["action"] for entry in parts["audit"].entries()]  # type: ignore[union-attr]
    assert "send_delivered" in audit


def test_negative_send_commands_fail_closed() -> None:
    with pytest.raises(NotificationError, match="send_channels_invalid"):
        command(channels=("fax",))
    with pytest.raises(NotificationError, match="send_channel_policy_invalid"):
        command(policy="spam")
    with pytest.raises(NotificationError, match="send_recipient_required"):
        SendCommand("s", "t", 1, "st", "g", "", "en", {}, ("inbox",), "strict", "s")
    engine, _, _, _ = service()
    with pytest.raises(NotificationError, match="template_version_not_found"):
        engine.send(command("send-x", template="unknown_template"))
    with pytest.raises(NotificationError, match="recipient_token_missing"):
        engine.send(command("send-y", channels=("push",), policy="failover"))


def test_security_tokens_are_stored_encrypted_with_stable_fingerprints() -> None:
    cipher = _cipher()
    token_store = DeviceTokenStore(cipher)
    token = token_store.register("player-1", "email", "player@example.test", now="t0")
    assert token.fingerprint != "player@example.test"
    assert "player@example.test" not in cipher.encrypt("player@example.test")
    stored = token_store._tokens[token.fingerprint]  # noqa: SLF001 - storage inspection
    assert "player@example.test" not in stored
    assert cipher.decrypt(stored) == "player@example.test"


def test_scheduled_sends_wait_for_their_window() -> None:
    engine, _, _, _ = service()
    outcome = engine.send(command("send-later", scheduled_at=NOW + timedelta(hours=1)))
    assert outcome.status == "deferred"
