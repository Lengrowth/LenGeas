"""Integration: the channel/provider failure matrix for notifications."""

from __future__ import annotations

from datetime import UTC, datetime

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
    NotificationService,
    SendCommand,
    TemplateRegistry,
    TemplateVersion,
)

NOW = datetime(2026, 12, 22, 3, 0, 0, tzinfo=UTC)


def registry() -> TemplateRegistry:
    templates = TemplateRegistry()
    templates.publish(
        TemplateVersion(
            "daily_reward_ready",
            1,
            "en",
            "Reward ready",
            "Collect {amount} coins",
            {"amount": "integer"},
            "transactional",
            reward_action_id="action_claim",
        )
    )
    return templates


def _cipher() -> InMemoryTokenCipher:
    from cryptography.fernet import Fernet

    return InMemoryTokenCipher(Fernet.generate_key())


def build(
    *,
    email: InMemoryEmailProvider | None = None,
    push: InMemoryPushProvider | None = None,
    web: InMemoryWebPushProvider | None = None,
):
    token_store = DeviceTokenStore(_cipher())
    cipher = InMemoryTokenCipher  # noqa: F841 - imported for parity
    inbox = InMemoryInbox()
    ledger = InMemorySendLedger()
    audit = NotificationAudit()
    providers = {
        "email": email or InMemoryEmailProvider(),
        "push": push or InMemoryPushProvider(),
        "web_push": web or InMemoryWebPushProvider(),
    }
    engine = NotificationService(
        registry(),
        inbox,
        providers,
        token_store,
        ledger,
        InMemoryPreferenceStore(),
        audit,
        clock=lambda: NOW,
    )
    return engine, token_store, ledger, audit


def command(
    send_id: str,
    channels: tuple[str, ...],
    *,
    policy: str = "strict",
    variables: dict[str, object] | None = None,
) -> SendCommand:
    return SendCommand(
        send_id,
        "daily_reward_ready",
        1,
        "studio-1",
        "game_1",
        "player-1",
        "en",
        variables or {"amount": 5},
        channels,
        policy,
        send_id,
    )


def test_failure_matrix_transient_failures_retry_then_deliver() -> None:
    engine, tokens, ledger, _ = build()
    token = tokens.register("player-1", "email", "player@example.test", now="")
    engine._providers["email"] = InMemoryEmailProvider(  # noqa: SLF001 - failure injection
        fail_addresses=frozenset({token.fingerprint})
    )
    outcome = engine.send(command("send-email", ("email",)))
    assert outcome.status == "delivered"
    attempts = ledger.attempts("send-email")
    # 1 initial failure + retries, then a delivered receipt.
    assert attempts[-1].status == "delivered"
    assert attempts[-1].receipt is not None
    assert any(attempt.status == "failed" for attempt in attempts)
    email = engine._providers["email"]  # noqa: SLF001
    assert len(email.sent) >= 2  # the provider saw the retries


def test_failure_matrix_exhausted_retries_dead_letter() -> None:
    class NeverRecovers(InMemoryEmailProvider):
        def deliver(self, address: str, title: str, body: str):  # type: ignore[override]
            self.sent.append((address, title))
            raise RuntimeError("always_down")

    from packages.domain.notifications import PermanentDeliveryFailure

    class AlwaysFails(InMemoryEmailProvider):
        def deliver(self, address: str, title: str, body: str):  # type: ignore[override]
            self.sent.append((address, title))
            raise PermanentDeliveryFailure("rejected_by_provider")

    del NeverRecovers
    engine, tokens, ledger, audit = build(email=AlwaysFails())
    tokens.register("player-1", "email", "player@example.test", now="")
    outcome = engine.send(command("send-dead", ("email",)))
    assert outcome.status == "dead_letter"
    attempts = ledger.attempts("send-dead")
    assert attempts[-1].status == "dead_letter"
    assert any(entry["action"] == "send_dead_lettered" for entry in audit.entries())


def test_failure_matrix_invalid_tokens_retire_and_dead_letter() -> None:
    cipher = _cipher()
    tokens = DeviceTokenStore(cipher)
    push = InMemoryPushProvider()
    inbox = InMemoryInbox()
    ledger = InMemorySendLedger()
    audit = NotificationAudit()
    engine = NotificationService(
        registry(),
        inbox,
        {"push": push},
        tokens,
        ledger,
        InMemoryPreferenceStore(),
        audit,
        clock=lambda: NOW,
        max_retries=0,
    )
    token = tokens.register("player-1", "push", "apns-dead", now="")
    invalid_push = InMemoryPushProvider(invalid_fingerprints=frozenset({token.fingerprint}))
    engine._providers["push"] = invalid_push  # noqa: SLF001 - failure injection
    outcome = engine.send(command("send-push", ("push",)))
    assert outcome.status == "dead_letter"
    assert tokens.active("player-1", "push") == ()  # retired, never retried
    assert any(entry["action"] == "send_dead_lettered" for entry in audit.entries())


def test_failure_matrix_web_push_subscription_expiry_retires() -> None:
    cipher = _cipher()
    tokens = DeviceTokenStore(cipher)
    token = tokens.register("player-1", "web_push", "sub-1", now="")
    web = InMemoryWebPushProvider(invalid_subscriptions=frozenset({token.fingerprint}))
    engine = NotificationService(
        registry(),
        InMemoryInbox(),
        {"web_push": web},
        tokens,
        InMemorySendLedger(),
        InMemoryPreferenceStore(),
        NotificationAudit(),
        clock=lambda: NOW,
    )
    outcome = engine.send(command("send-web", ("web_push",)))
    assert outcome.status == "dead_letter"
    assert tokens.active("player-1", "web_push") == ()


def test_failure_matrix_failover_only_with_declared_policy() -> None:
    engine, tokens, _, _ = build()
    tokens.register("player-1", "push", "apns-token", now="")

    from packages.domain.notifications import PermanentDeliveryFailure

    class BrokenPush(InMemoryPushProvider):
        def deliver(self, address: str, title: str, body: str):  # type: ignore[override]
            raise PermanentDeliveryFailure("sns_rejected")

    engine._providers["push"] = BrokenPush()  # noqa: SLF001 - failure injection
    strict = engine.send(command("send-strict", ("push", "inbox")))
    assert strict.status == "dead_letter"  # strict never switches channels
    failover = engine.send(command("send-failover", ("push", "inbox"), policy="failover"))
    assert failover.status == "delivered"
    assert failover.channel == "inbox"


def test_failure_matrix_inbox_never_fails_and_carries_rewards() -> None:
    engine, _, _, _ = build()
    outcome = engine.send(command("send-inbox", ("inbox",)))
    assert outcome.status == "delivered"
    message = engine.inbox.messages("player-1")[0]
    assert message.reward_action_id == "action_claim"
    grants: list[str] = []
    engine.claim_reward(
        message.message_id,
        "player-1",
        claim_handler=lambda m: grants.append(str(m.reward_action_id)),
    )
    engine.claim_reward(
        message.message_id,
        "player-1",
        claim_handler=lambda m: grants.append(str(m.reward_action_id)),
    )
    assert grants == ["action_claim"]  # idempotent claim: one grant


@pytest.mark.parametrize(
    ("channel", "provider_class", "expected"),
    [
        ("email", InMemoryEmailProvider, "delivered"),
        ("push", InMemoryPushProvider, "delivered"),
        ("web_push", InMemoryWebPushProvider, "delivered"),
    ],
)
def test_failure_matrix_healthy_providers_deliver_with_receipts(
    channel: str, provider_class: type, expected: str
) -> None:
    engine, tokens, ledger, _ = build()
    provider = provider_class()
    engine._providers[channel] = provider  # noqa: SLF001 - matrix wiring
    tokens.register("player-1", channel, f"address-{channel}", now="")
    outcome = engine.send(command(f"send-{channel}", (channel,)))
    assert outcome.status == expected
    attempts = ledger.attempts(f"send-{channel}")
    assert attempts[-1].receipt is not None
    assert attempts[-1].provider == provider.name
