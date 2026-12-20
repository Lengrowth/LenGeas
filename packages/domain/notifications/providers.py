"""Notification providers: inbox, Resend email, SNS push, VAPID web push."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Protocol


class ProviderError(ValueError):
    """A provider interaction violated its receipt or token contract."""


class TransientDeliveryFailure(RuntimeError):
    """The provider failed temporarily; the send retries with backoff."""


class PermanentDeliveryFailure(RuntimeError):
    """The provider rejected the send permanently; it dead-letters."""


class InvalidRecipient(RuntimeError):
    """The provider reports the token/subscription as invalid; retire it."""


@dataclass(frozen=True, slots=True)
class ProviderReceipt:
    provider: str
    message_id: str
    delivered: bool


class DeliveryProvider(Protocol):
    name: str

    def deliver(self, address: str, title: str, body: str) -> ProviderReceipt: ...


@dataclass(frozen=True, slots=True)
class DeviceToken:
    player_id: str
    channel: str  # "email" | "push" | "web_push"
    address: str
    fingerprint: str
    created_at: str
    retired_at: str | None = None
    retired_reason: str | None = None


class DeviceTokenStore:
    """Token records with an injectable cipher hook and lifecycle rules.

    Addresses are stored encrypted through the injected cipher; the
    plain address never persists. Rotation replaces the record;
    invalid tokens retire instead of failing forever; account deletion
    retires every token for the player.
    """

    def __init__(self, cipher: Any) -> None:
        self._lock = threading.RLock()
        self._cipher = cipher
        self._tokens: dict[str, str] = {}  # fingerprint -> encrypted address
        self._meta: dict[str, DeviceToken] = {}

    def register(self, player_id: str, channel: str, address: str, *, now: str) -> DeviceToken:
        fingerprint = self._cipher.fingerprint(address)
        encrypted = self._cipher.encrypt(address)
        token = DeviceToken(player_id, channel, address, fingerprint, now)
        with self._lock:
            self._tokens[fingerprint] = encrypted
            self._meta[fingerprint] = token
        return token

    def rotate(
        self, player_id: str, channel: str, old_fingerprint: str, address: str, *, now: str
    ) -> DeviceToken:
        self.retire(old_fingerprint, reason="rotated", now=now)
        return self.register(player_id, channel, address, now=now)

    def retire(self, fingerprint: str, *, reason: str, now: str) -> None:
        with self._lock:
            meta = self._meta.get(fingerprint)
            if meta is None:
                raise ProviderError("token_not_found")
            self._meta[fingerprint] = DeviceToken(
                meta.player_id,
                meta.channel,
                meta.address,
                meta.fingerprint,
                meta.created_at,
                now,
                reason,
            )
            self._tokens.pop(fingerprint, None)

    def retire_all_for_player(self, player_id: str, *, reason: str, now: str) -> int:
        count = 0
        with self._lock:
            for meta in list(self._meta.values()):
                if meta.player_id == player_id and meta.retired_at is None:
                    self.retire(meta.fingerprint, reason=reason, now=now)
                    count += 1
        return count

    def active(self, player_id: str, channel: str) -> tuple[DeviceToken, ...]:
        with self._lock:
            return tuple(
                meta
                for meta in self._meta.values()
                if meta.player_id == player_id
                and meta.channel == channel
                and meta.retired_at is None
            )

    def lookup(self, fingerprint: str) -> DeviceToken | None:
        with self._lock:
            return self._meta.get(fingerprint)


class TokenCipher(Protocol):
    """Encrypts device addresses at rest; production injects the KMS cipher."""

    def encrypt(self, address: str) -> str: ...
    def decrypt(self, stored: str) -> str: ...
    def fingerprint(self, address: str) -> str: ...


class InMemoryTokenCipher:
    """Reversible local cipher (Fernet) with a deterministic HMAC fingerprint.

    Production replaces this with the KMS-backed cipher; the interface is
    identical. Plain addresses never persist unencrypted.
    """

    def __init__(self, secret: bytes) -> None:
        if not secret:
            raise ProviderError("token_cipher_secret_required")
        from cryptography.fernet import Fernet

        self._fernet = Fernet(secret)
        self._secret = secret

    def encrypt(self, address: str) -> str:
        return self._fernet.encrypt(address.encode("utf-8")).decode("ascii")

    def decrypt(self, stored: str) -> str:
        return self._fernet.decrypt(stored.encode("ascii")).decode("utf-8")

    def fingerprint(self, address: str) -> str:
        import hashlib
        import hmac

        return hmac.new(self._secret, f"fp:{address}".encode(), hashlib.sha256).hexdigest()


class InMemoryEmailProvider:
    """Resend-shaped provider with one-shot transient failures.

    The service hands providers the recipient token fingerprint; the
    provider maps it to the external destination. Failures inject per
    fingerprint.
    """

    name = "resend"

    def __init__(self, *, fail_addresses: frozenset[str] = frozenset()) -> None:
        self._failures = set(fail_addresses)
        self.sent: list[tuple[str, str]] = []

    def deliver(self, address: str, title: str, body: str) -> ProviderReceipt:
        self.sent.append((address, title))
        if address in self._failures:
            self._failures.discard(address)  # the outage is transient
            raise TransientDeliveryFailure("resend_unavailable")
        return ProviderReceipt("resend", f"re-{len(self.sent)}", True)


class InMemoryPushProvider:
    """Amazon SNS APNs/FCM-shaped provider with injectable failures."""

    name = "sns"

    def __init__(
        self,
        *,
        fail_fingerprints: frozenset[str] = frozenset(),
        invalid_fingerprints: frozenset[str] = frozenset(),
    ) -> None:
        self._fail = fail_fingerprints
        self._invalid = invalid_fingerprints
        self.sent: list[str] = []

    def deliver(self, address: str, title: str, body: str) -> ProviderReceipt:
        # Address is the token fingerprint for push channels.
        self.sent.append(address)
        if address in self._invalid:
            raise InvalidRecipient("token_invalid")
        if address in self._fail:
            raise TransientDeliveryFailure("sns_throttled")
        return ProviderReceipt("sns", f"sns-{len(self.sent)}", True)


class InMemoryWebPushProvider:
    """VAPID web push shaped provider with injectable failures."""

    name = "webpush"

    def __init__(
        self,
        *,
        invalid_subscriptions: frozenset[str] = frozenset(),
    ) -> None:
        self._invalid = invalid_subscriptions
        self.sent: list[str] = []

    def deliver(self, address: str, title: str, body: str) -> ProviderReceipt:
        self.sent.append(address)
        if address in self._invalid:
            raise InvalidRecipient("subscription_expired")
        return ProviderReceipt("webpush", f"wp-{len(self.sent)}", True)
