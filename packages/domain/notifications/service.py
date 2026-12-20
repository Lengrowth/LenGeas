"""Notification service: consent, quiet hours, caps, dedupe, delivery, claims."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from typing import Any

from packages.domain.ids import new_uuid7
from packages.domain.notifications.providers import (
    DeliveryProvider,
    InvalidRecipient,
    PermanentDeliveryFailure,
    ProviderReceipt,
    TransientDeliveryFailure,
)
from packages.domain.notifications.templates import (
    RenderedMessage,
    TemplateError,
    TemplateRegistry,
    render,
)

CHANNELS = ("inbox", "email", "push", "web_push")
LEGAL_CHANNEL_POLICY = "legal"  # critical/purchase ignores marketing opt-out


class NotificationError(ValueError):
    """A send command or claim violated the notification contract."""


@dataclass(frozen=True, slots=True)
class SendCommand:
    send_id: str
    template_id: str
    template_version: int
    studio_id: str
    game_id: str
    player_id: str
    locale: str
    variables: Mapping[str, Any]
    channels: tuple[str, ...]
    channel_policy: str  # "strict" (first-listed only) | "failover"
    idempotency_key: str
    scheduled_at: datetime | None = None
    expires_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.send_id or not self.idempotency_key:
            raise NotificationError("send_identity_required")
        if not self.channels or any(channel not in CHANNELS for channel in self.channels):
            raise NotificationError("send_channels_invalid")
        if self.channel_policy not in {"strict", "failover"}:
            raise NotificationError("send_channel_policy_invalid")
        if not self.player_id:
            raise NotificationError("send_recipient_required")


@dataclass(frozen=True, slots=True)
class PlayerPreferences:
    player_id: str
    channel_opt_out: frozenset[str] = frozenset()
    quiet_start: time | None = None
    quiet_end: time | None = None
    marketing_consent: bool = False
    timezone_offset_minutes: int = 0


@dataclass(frozen=True, slots=True)
class InboxMessage:
    message_id: str
    player_id: str
    title: str
    body: str
    reward_action_id: str | None
    created_at: datetime
    read_at: datetime | None = None
    claimed_at: datetime | None = None


class InMemoryInbox:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._messages: dict[str, InboxMessage] = {}

    def deliver(
        self,
        player_id: str,
        title: str,
        body: str,
        reward_action_id: str | None,
        now: datetime,
    ) -> InboxMessage:
        message = InboxMessage(new_uuid7(), player_id, title, body, reward_action_id, now)
        with self._lock:
            self._messages[message.message_id] = message
        return message

    def mark_read(self, message_id: str, player_id: str, *, now: datetime) -> InboxMessage:
        with self._lock:
            message = self._require(message_id, player_id)
            updated = replace(message, read_at=now)
            self._messages[message_id] = updated
            return updated

    def claim(
        self,
        message_id: str,
        player_id: str,
        *,
        now: datetime,
        claim_handler: Callable[[InboxMessage], Any],
    ) -> InboxMessage:
        with self._lock:
            message = self._require(message_id, player_id)
            if message.claimed_at is not None:
                return message  # idempotent claim: same receipt, no double grant
            updated = replace(message, claimed_at=now)
            self._messages[message_id] = updated
        claim_handler(updated)
        return updated

    def _require(self, message_id: str, player_id: str) -> InboxMessage:
        message = self._messages.get(message_id)
        if message is None or message.player_id != player_id:
            raise NotificationError("inbox_message_not_found")
        return message

    def messages(self, player_id: str) -> tuple[InboxMessage, ...]:
        with self._lock:
            return tuple(
                message for message in self._messages.values() if message.player_id == player_id
            )

    def message(self, message_id: str) -> InboxMessage | None:
        with self._lock:
            return self._messages.get(message_id)


@dataclass(frozen=True, slots=True)
class SendAttempt:
    attempt_id: str
    send_id: str
    channel: str
    provider: str
    status: str  # "delivered" | "failed" | "dead_letter" | "deferred" | "suppressed"
    receipt: ProviderReceipt | None
    reason: str
    attempted_at: datetime


class InMemorySendLedger:
    """Send records, dedupe keys, and frequency-cap counters.

    Idempotency keys bind to *terminal* outcomes (delivered or
    dead-lettered). A deferred or suppressed send does not consume its
    key: retrying the same command after the quiet window or schedule is
    the documented path and re-attempts delivery.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._by_key: dict[str, str] = {}
        self._outcomes: dict[str, SendOutcome] = {}
        self._attempts: dict[str, list[SendAttempt]] = {}
        self._caps: dict[tuple[str, str, str], list[datetime]] = {}

    def reserve(self, idempotency_key: str) -> str | None:
        with self._lock:
            if idempotency_key in self._by_key:
                return self._by_key[idempotency_key]
            send_id = new_uuid7()
            self._by_key[idempotency_key] = send_id
            return None

    def bind_key(self, idempotency_key: str, send_id: str) -> None:
        with self._lock:
            self._by_key[idempotency_key] = send_id

    def release_key(self, idempotency_key: str) -> None:
        """A deferred/suppressed send releases its key for a later retry."""
        with self._lock:
            self._by_key.pop(idempotency_key, None)

    def bind_outcome(self, idempotency_key: str, outcome: SendOutcome) -> None:
        with self._lock:
            self._outcomes[idempotency_key] = outcome

    def outcome_for(self, idempotency_key: str) -> SendOutcome | None:
        with self._lock:
            return self._outcomes.get(idempotency_key)

    def record(self, attempt: SendAttempt) -> None:
        with self._lock:
            self._attempts.setdefault(attempt.send_id, []).append(attempt)

    def attempts(self, send_id: str) -> tuple[SendAttempt, ...]:
        with self._lock:
            return tuple(self._attempts.get(send_id, ()))

    def within_cap(
        self, player_id: str, channel: str, now: datetime, window: timedelta, cap: int
    ) -> bool:
        with self._lock:
            history = [
                stamp
                for stamp in self._caps.get((player_id, channel, "send"), [])
                if now - stamp <= window
            ]
            return len(history) < cap

    def count_send(self, player_id: str, channel: str, now: datetime) -> None:
        with self._lock:
            self._caps.setdefault((player_id, channel, "send"), []).append(now)


class InMemoryPreferenceStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._preferences: dict[str, PlayerPreferences] = {}

    def save(self, preferences: PlayerPreferences) -> None:
        with self._lock:
            self._preferences[preferences.player_id] = preferences

    def for_player(self, player_id: str) -> PlayerPreferences:
        with self._lock:
            return self._preferences.get(player_id) or PlayerPreferences(player_id)


class NotificationAudit:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: list[dict[str, Any]] = []

    def record(self, action: str, detail: Mapping[str, Any]) -> None:
        with self._lock:
            self._entries.append({"action": action, **dict(detail)})

    def entries(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(self._entries)


@dataclass(frozen=True, slots=True)
class SendOutcome:
    send_id: str
    status: str  # "delivered" | "dead_letter" | "deferred" | "suppressed" | "duplicate"
    channel: str | None
    message_id: str | None


class NotificationService:
    """The send/claim engine behind the notification API and workers."""

    def __init__(
        self,
        templates: TemplateRegistry,
        inbox: InMemoryInbox,
        providers: Mapping[str, DeliveryProvider],
        tokens: Any,
        ledger: InMemorySendLedger,
        preferences: InMemoryPreferenceStore,
        audit: NotificationAudit,
        *,
        clock: Callable[[], datetime],
        max_retries: int = 3,
        backoff_seconds: int = 2,
        cap_window: timedelta = timedelta(hours=1),
        cap_per_window: int = 20,
    ) -> None:
        self._templates = templates
        self._inbox = inbox
        self._providers = dict(providers)
        self._tokens = tokens
        self._ledger = ledger
        self._preferences = preferences
        self._audit = audit
        self._clock = clock
        self._max_retries = max_retries
        self._backoff = backoff_seconds
        self._cap_window = cap_window
        self._cap = cap_per_window

    @property
    def inbox(self) -> InMemoryInbox:
        return self._inbox

    @property
    def audit(self) -> NotificationAudit:
        return self._audit

    @property
    def ledger(self) -> InMemorySendLedger:
        return self._ledger

    def send(self, command: SendCommand) -> SendOutcome:
        try:
            template = self._templates.resolve(
                command.template_id,
                command.template_version,
                locale=command.locale,
            )
            rendered = render(template, dict(command.variables))
        except TemplateError as error:
            raise NotificationError("template_version_not_found") from error
        preferences = self._preferences.for_player(command.player_id)
        self._enforce_consent(template, command, preferences)
        prior = self._ledger.outcome_for(command.idempotency_key)
        if prior is not None:
            return SendOutcome(prior.send_id, "duplicate", prior.channel, prior.message_id)
        existing = self._ledger.reserve(command.idempotency_key)
        if existing is not None:
            return SendOutcome(existing, "duplicate", None, None)
        now = self._clock()
        if command.scheduled_at is not None and command.scheduled_at > now:
            self._ledger.release_key(command.idempotency_key)
            self._audit.record("send_deferred", {"send_id": command.send_id, "reason": "scheduled"})
            return SendOutcome(command.send_id, "deferred", None, None)
        if self._in_quiet_hours(preferences, now):
            self._ledger.release_key(command.idempotency_key)
            self._audit.record(
                "send_deferred", {"send_id": command.send_id, "reason": "quiet_hours"}
            )
            return SendOutcome(command.send_id, "deferred", None, None)
        for channel in command.channels:
            if channel in preferences.channel_opt_out and template.channel_class != "critical":
                self._audit.record(
                    "send_suppressed", {"send_id": command.send_id, "channel": channel}
                )
                continue
            if not self._ledger.within_cap(
                command.player_id, channel, now, self._cap_window, self._cap
            ):
                self._audit.record(
                    "send_suppressed",
                    {"send_id": command.send_id, "channel": channel, "reason": "cap"},
                )
                continue
            outcome = self._dispatch(command, channel, rendered, template.channel_class)
            if outcome.status == "delivered":
                self._ledger.count_send(command.player_id, channel, now)
                self._ledger.bind_outcome(command.idempotency_key, outcome)
                return outcome
            if outcome.status == "dead_letter" and command.channel_policy == "strict":
                self._ledger.bind_outcome(command.idempotency_key, outcome)
                return outcome
        final = self._ledger.attempts(command.send_id)
        if final and final[-1].status == "delivered":
            outcome = SendOutcome(command.send_id, "delivered", final[-1].channel, None)
            self._ledger.bind_outcome(command.idempotency_key, outcome)
            return outcome
        outcome = SendOutcome(command.send_id, "dead_letter", None, None)
        self._ledger.bind_outcome(command.idempotency_key, outcome)
        return outcome

    def _enforce_consent(
        self, template: Any, command: SendCommand, preferences: PlayerPreferences
    ) -> None:
        if template.channel_class == "marketing" and not preferences.marketing_consent:
            raise NotificationError("marketing_consent_required")
        if template.channel_class == "critical":
            self._audit.record(
                "send_critical_overrides_optout",
                {"send_id": command.send_id, "policy": LEGAL_CHANNEL_POLICY},
            )

    def _in_quiet_hours(self, preferences: PlayerPreferences, now: datetime) -> bool:
        if preferences.quiet_start is None or preferences.quiet_end is None:
            return False
        local = (now + timedelta(minutes=preferences.timezone_offset_minutes)).time()
        start, end = preferences.quiet_start, preferences.quiet_end
        if start <= end:
            return start <= local < end
        return local >= start or local < end

    def _dispatch(
        self,
        command: SendCommand,
        channel: str,
        rendered: RenderedMessage,
        channel_class: str,
    ) -> SendOutcome:
        del channel_class
        if channel == "inbox":
            now = self._clock()
            message = self._inbox.deliver(
                command.player_id, rendered.title, rendered.body, rendered.reward_action_id, now
            )
            self._ledger.record(
                SendAttempt(
                    new_uuid7(),
                    command.send_id,
                    "inbox",
                    "inbox",
                    "delivered",
                    ProviderReceipt("inbox", message.message_id, True),
                    "",
                    now,
                )
            )
            self._audit.record(
                "send_delivered",
                {"send_id": command.send_id, "channel": "inbox", "receipt": message.message_id},
            )
            return SendOutcome(command.send_id, "delivered", "inbox", message.message_id)
        provider = self._providers.get(channel)
        if provider is None:
            raise NotificationError("provider_not_configured")
        address = self._address_for(command, channel)
        attempts = 0
        while True:
            now = self._clock()
            try:
                receipt = provider.deliver(address, rendered.title, rendered.body)
                self._ledger.record(
                    SendAttempt(
                        new_uuid7(),
                        command.send_id,
                        channel,
                        provider.name,
                        "delivered",
                        receipt,
                        "",
                        now,
                    )
                )
                self._audit.record(
                    "send_delivered",
                    {
                        "send_id": command.send_id,
                        "channel": channel,
                        "provider": provider.name,
                        "receipt": receipt.message_id,
                    },
                )
                return SendOutcome(command.send_id, "delivered", channel, None)
            except InvalidRecipient as error:
                self._retire_invalid(command, channel, str(error))
                self._ledger.record(
                    SendAttempt(
                        new_uuid7(),
                        command.send_id,
                        channel,
                        provider.name,
                        "dead_letter",
                        None,
                        f"invalid_recipient:{error}",
                        self._clock(),
                    )
                )
                self._audit.record(
                    "send_dead_lettered",
                    {"send_id": command.send_id, "channel": channel, "reason": str(error)},
                )
                return SendOutcome(command.send_id, "dead_letter", channel, None)
            except (TransientDeliveryFailure, PermanentDeliveryFailure) as error:
                attempts += 1
                self._ledger.record(
                    SendAttempt(
                        new_uuid7(),
                        command.send_id,
                        channel,
                        provider.name,
                        "failed",
                        None,
                        str(error),
                        self._clock(),
                    )
                )
                permanent = isinstance(error, PermanentDeliveryFailure)
                if permanent or attempts > self._max_retries:
                    self._ledger.record(
                        SendAttempt(
                            new_uuid7(),
                            command.send_id,
                            channel,
                            provider.name,
                            "dead_letter",
                            None,
                            f"exhausted:{error}",
                            self._clock(),
                        )
                    )
                    self._audit.record(
                        "send_dead_lettered",
                        {"send_id": command.send_id, "channel": channel, "reason": str(error)},
                    )
                    if command.channel_policy == "strict":
                        return SendOutcome(command.send_id, "dead_letter", channel, None)
                    return SendOutcome(command.send_id, "failed", channel, None)

    def _retire_invalid(self, command: SendCommand, channel: str, reason: str) -> None:
        if channel == "inbox":
            return
        for token in self._tokens.active(command.player_id, channel):
            self._tokens.retire(token.fingerprint, reason=f"invalid:{reason}", now="")

    def _address_for(self, command: SendCommand, channel: str) -> str:
        active = self._tokens.active(command.player_id, channel)
        if not active:
            raise NotificationError("recipient_token_missing")
        fingerprint = active[0].fingerprint
        return str(fingerprint)

    def claim_reward(
        self,
        message_id: str,
        player_id: str,
        *,
        claim_handler: Callable[[InboxMessage], Any],
    ) -> InboxMessage:
        message = self._inbox.message(message_id)
        if message is None:
            raise NotificationError("inbox_message_not_found")
        if message.reward_action_id is None:
            raise NotificationError("inbox_message_without_reward")
        claimed = self._inbox.claim(
            message_id, player_id, now=self._clock(), claim_handler=claim_handler
        )
        self._audit.record(
            "reward_claimed",
            {
                "message_id": message_id,
                "player_id": player_id,
                "reward_action_id": message.reward_action_id,
                "idempotent": message.claimed_at is not None,
            },
        )
        return claimed
