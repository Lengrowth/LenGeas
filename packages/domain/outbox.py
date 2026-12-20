"""Transactional outbox records, publisher leases, and broker publication.

The state mutation and the outbox insert share one persistence transaction
elsewhere; this module owns everything after commit: leasing pending
records, publishing with producer idempotence, recording broker metadata,
dead-lettering, backlog replay, and stall detection. Delivery is
at-least-once; ordering is guaranteed only within a partition key.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from packages.domain.ids import new_uuid7

ENVIRONMENT_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
EVENT_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+\.v[0-9]+$")
UUIDV7_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
STATUS_PENDING = "pending"
STATUS_RETRYING = "retrying"
STATUS_DELIVERED = "delivered"
STATUS_DEAD_LETTER = "dead_letter"


class OutboxError(ValueError):
    """An outbox operation violated its lease, partition, or delivery contract."""


class BrokerUnavailable(RuntimeError):
    """The broker transport is down; retries do not consume delivery attempts."""

    def __init__(self, reason: str = "broker_unavailable") -> None:
        super().__init__(reason)
        self.reason = reason


class BrokerRejected(RuntimeError):
    """The broker refused a record; the delivery attempt is consumed."""


def event_domain(event_type: str) -> str:
    if not EVENT_TYPE_PATTERN.fullmatch(event_type):
        raise OutboxError("event_type_invalid")
    return event_type.split(".", 1)[0]


def topic_name(environment: str, domain: str) -> str:
    if not ENVIRONMENT_PATTERN.fullmatch(environment):
        raise OutboxError("environment_invalid")
    if not re.fullmatch(r"^[a-z][a-z0-9_]{1,63}$", domain):
        raise OutboxError("topic_domain_invalid")
    return f"lengeas.{environment}.{domain}.v1"


def dead_letter_topic_name(environment: str, domain: str) -> str:
    if not ENVIRONMENT_PATTERN.fullmatch(environment):
        raise OutboxError("environment_invalid")
    if not re.fullmatch(r"^[a-z][a-z0-9_]{1,63}$", domain):
        raise OutboxError("topic_domain_invalid")
    return f"lengeas.{environment}.{domain}.dlq.v1"


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    """The committed event record before broker publication."""

    event_id: str
    event_type: str
    occurred_at: datetime
    producer: str
    studio_id: str
    game_id: str
    player_id: str | None
    definition_digest: str
    correlation_id: str
    payload: Mapping[str, Any]
    causation_id: str | None = None
    traceparent: str | None = None
    match_id: str | None = None
    subject_id: str | None = None

    def __post_init__(self) -> None:
        if not UUIDV7_PATTERN.fullmatch(self.event_id):
            raise OutboxError("event_id_invalid")
        if not EVENT_TYPE_PATTERN.fullmatch(self.event_type):
            raise OutboxError("event_type_invalid")
        if not self.producer:
            raise OutboxError("producer_required")
        if not self.studio_id or not self.game_id:
            raise OutboxError("event_scope_required")
        if not self.definition_digest:
            raise OutboxError("definition_digest_required")
        if not self.correlation_id:
            raise OutboxError("correlation_id_required")
        if not self.payload and not isinstance(self.payload, dict):
            raise OutboxError("payload_invalid")
        if self.partition_class == "unknown":
            raise OutboxError("partition_key_unavailable")

    @property
    def domain(self) -> str:
        return event_domain(self.event_type)

    @property
    def partition_class(self) -> str:
        if self.match_id is not None:
            return "match"
        if self.player_id is not None:
            return "player"
        return "unknown"

    def partition_key(self) -> str:
        if self.match_id is not None:
            return self.match_id
        if self.player_id is not None:
            return f"{self.game_id}:{self.player_id}"
        raise OutboxError("partition_key_unavailable")

    def topic(self, environment: str) -> str:
        return topic_name(environment, self.domain)

    def envelope(self) -> dict[str, Any]:
        """The public wire envelope from docs/09."""
        occurred = (
            self.occurred_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
            if self.occurred_at.tzinfo
            else self.occurred_at.isoformat()
        )
        return {
            "event_id": self.event_id,
            "type": self.event_type,
            "occurred_at": occurred,
            "producer": self.producer,
            "studio_id": self.studio_id,
            "game_id": self.game_id,
            "player_id": self.player_id,
            "match_id": self.match_id,
            "subject_id": self.subject_id,
            "definition_digest": self.definition_digest,
            "correlation_id": self.correlation_id,
            "causation_id": self.causation_id,
            "traceparent": self.traceparent,
            "payload": dict(self.payload),
        }

    def canonical_bytes(self) -> bytes:
        return json.dumps(
            self.envelope(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")


@dataclass(frozen=True, slots=True)
class BrokerDelivery:
    topic: str
    partition: int
    offset: int
    sequence: int
    producer_id: str
    key: str
    deduplicated: bool = False


class EventBroker(Protocol):
    def publish(
        self, topic: str, key: str, event: OutboxEvent, producer_id: str
    ) -> BrokerDelivery: ...

    def dead_letter(self, topic: str, event: OutboxEvent, reason: str) -> None: ...


class InMemoryEventBroker:
    """Thread-safe broker with per-(producer, key) idempotent sequences.

    ``set_available(False)`` models a broker outage: every publish raises
    :class:`BrokerUnavailable` until availability returns, exactly like a
    dead MSK route. Re-publishing the same ``event_id`` from the same
    producer returns the original delivery instead of duplicating the
    record, which is the producer-idempotence guarantee the publisher
    relies on after a crash between publish and the delivered mark.
    """

    def __init__(self, *, partitions: int = 12) -> None:
        if partitions < 1:
            raise OutboxError("broker_partitions_invalid")
        self._lock = threading.RLock()
        self._partitions = partitions
        self._logs: dict[tuple[str, int], list[tuple[OutboxEvent, BrokerDelivery]]] = {}
        self._sequences: dict[tuple[str, str, str], int] = {}
        self._delivered: dict[tuple[str, str], BrokerDelivery] = {}
        self._dead_letters: list[tuple[str, OutboxEvent, str]] = []
        self._available = True

    def set_available(self, available: bool) -> None:
        with self._lock:
            self._available = available

    @property
    def available(self) -> bool:
        with self._lock:
            return self._available

    def publish(self, topic: str, key: str, event: OutboxEvent, producer_id: str) -> BrokerDelivery:
        with self._lock:
            if not self._available:
                raise BrokerUnavailable()
            identity = (producer_id, event.event_id)
            if identity in self._delivered:
                return replace(self._delivered[identity], deduplicated=True)
            partition = self.partition_for(key)
            sequence_key = (producer_id, topic, key)
            sequence = self._sequences.get(sequence_key, 0) + 1
            self._sequences[sequence_key] = sequence
            log = self._logs.setdefault((topic, partition), [])
            delivery = BrokerDelivery(topic, partition, len(log), sequence, producer_id, key)
            log.append((event, delivery))
            self._delivered[identity] = delivery
            return delivery

    def dead_letter(self, topic: str, event: OutboxEvent, reason: str) -> None:
        with self._lock:
            self._dead_letters.append((topic, event, reason))

    def partition_for(self, key: str) -> int:
        digest = hashlib.sha256(key.encode("utf-8")).digest()
        return int.from_bytes(digest[:8], "big") % self._partitions

    def log(self, topic: str) -> list[tuple[OutboxEvent, BrokerDelivery]]:
        with self._lock:
            collected: list[tuple[OutboxEvent, BrokerDelivery]] = []
            for (name, _partition), entries in sorted(self._logs.items()):
                if name == topic:
                    collected.extend(entries)
            collected.sort(key=lambda item: (item[1].partition, item[1].offset))
            return list(collected)

    def records(self, topic: str, *, key: str) -> list[OutboxEvent]:
        return [event for event, delivery in self.log(topic) if delivery.key == key]

    def dead_letters(self) -> tuple[tuple[str, OutboxEvent, str], ...]:
        with self._lock:
            return tuple(self._dead_letters)

    def lag(self, consumer_offsets: Mapping[str, int]) -> dict[str, int]:
        with self._lock:
            lag: dict[str, int] = {}
            for topic in sorted({name for name, _partition in self._logs}):
                total = sum(
                    len(entries) for (name, _), entries in self._logs.items() if name == topic
                )
                committed = int(consumer_offsets.get(topic, 0))
                lag[topic] = max(total - committed, 0)
            return lag


@dataclass(frozen=True, slots=True)
class OutboxLease:
    event: OutboxEvent
    lease_token: str
    lease_expires_at: datetime
    attempts: int
    status: str


class OutboxStore(Protocol):
    def append(self, event: OutboxEvent, *, created_at: datetime) -> bool: ...
    def lease_pending(
        self, *, now: datetime, limit: int, lease_seconds: int
    ) -> list[OutboxLease]: ...
    def complete(
        self, event_id: str, *, lease_token: str, delivery: BrokerDelivery, now: datetime
    ) -> None: ...
    def record_failure(
        self,
        event_id: str,
        *,
        lease_token: str,
        reason: str,
        now: datetime,
        next_retry_at: datetime,
    ) -> int: ...
    def release(self, event_id: str, *, lease_token: str, now: datetime) -> None: ...
    def dead_letter(
        self, event_id: str, *, lease_token: str, reason: str, now: datetime
    ) -> None: ...
    def counts(self, *, now: datetime, stall_seconds: int) -> dict[str, int]: ...
    def stalled(self, *, now: datetime, threshold_seconds: int) -> tuple[OutboxEvent, ...]: ...
    def record(self, event_id: str) -> OutboxLease | None: ...
    def delivery(self, event_id: str) -> BrokerDelivery | None: ...
    def created_at(self, event_id: str) -> datetime | None: ...
    def events(self, *, status: str | None = None) -> tuple[OutboxEvent, ...]: ...


@dataclass(slots=True)
class _StoredEvent:
    event: OutboxEvent
    status: str
    attempts: int
    created_at: datetime
    updated_at: datetime
    sequence: int = 0
    lease_token: str | None = None
    lease_expires_at: datetime | None = None
    next_retry_at: datetime | None = None
    delivery: BrokerDelivery | None = None
    last_reason: str = ""


class InMemoryOutboxStore:
    """Deterministic, thread-safe outbox store implementing the store contract."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, _StoredEvent] = {}
        self._append_sequence = 0

    def append(self, event: OutboxEvent, *, created_at: datetime) -> bool:
        with self._lock:
            if event.event_id in self._records:
                return False
            self._append_sequence += 1
            self._records[event.event_id] = _StoredEvent(
                event, STATUS_PENDING, 0, created_at, created_at, self._append_sequence
            )
            return True

    def lease_pending(self, *, now: datetime, limit: int, lease_seconds: int) -> list[OutboxLease]:
        if limit < 1:
            raise OutboxError("lease_limit_invalid")
        with self._lock:
            candidates = [
                record
                for record in self._records.values()
                if record.status in {STATUS_PENDING, STATUS_RETRYING}
                and self._lease_available(record, now)
                and (record.next_retry_at is None or record.next_retry_at <= now)
            ]
            candidates.sort(key=lambda record: (record.created_at, record.sequence))
            leases: list[OutboxLease] = []
            for record in candidates[:limit]:
                token = new_uuid7()
                expires_at = now + timedelta(seconds=lease_seconds)
                record.lease_token = token
                record.lease_expires_at = expires_at
                leases.append(
                    OutboxLease(record.event, token, expires_at, record.attempts, record.status)
                )
            return leases

    @staticmethod
    def _lease_available(record: _StoredEvent, now: datetime) -> bool:
        if record.lease_token is None:
            return True
        assert record.lease_expires_at is not None
        return record.lease_expires_at <= now

    def _held(self, event_id: str, lease_token: str, now: datetime) -> _StoredEvent:
        record = self._records.get(event_id)
        if record is None:
            raise OutboxError("event_not_found")
        if record.status not in {STATUS_PENDING, STATUS_RETRYING}:
            raise OutboxError("lease_not_held")
        if record.lease_token != lease_token:
            raise OutboxError("lease_not_held")
        assert record.lease_expires_at is not None
        if record.lease_expires_at <= now:
            raise OutboxError("lease_expired")
        return record

    def complete(
        self, event_id: str, *, lease_token: str, delivery: BrokerDelivery, now: datetime
    ) -> None:
        with self._lock:
            record = self._held(event_id, lease_token, now)
            record.status = STATUS_DELIVERED
            record.delivery = delivery
            record.updated_at = now
            record.lease_token = None
            record.lease_expires_at = None
            record.next_retry_at = None

    def record_failure(
        self,
        event_id: str,
        *,
        lease_token: str,
        reason: str,
        now: datetime,
        next_retry_at: datetime,
    ) -> int:
        with self._lock:
            record = self._held(event_id, lease_token, now)
            record.status = STATUS_RETRYING
            record.attempts += 1
            record.last_reason = reason
            record.updated_at = now
            record.next_retry_at = next_retry_at
            record.lease_token = None
            record.lease_expires_at = None
            return record.attempts

    def release(self, event_id: str, *, lease_token: str, now: datetime) -> None:
        with self._lock:
            record = self._records.get(event_id)
            if record is None:
                raise OutboxError("event_not_found")
            if record.lease_token != lease_token:
                raise OutboxError("lease_not_held")
            record.lease_token = None
            record.lease_expires_at = None
            record.updated_at = now

    def dead_letter(self, event_id: str, *, lease_token: str, reason: str, now: datetime) -> None:
        with self._lock:
            record = self._held(event_id, lease_token, now)
            record.status = STATUS_DEAD_LETTER
            record.last_reason = reason
            record.updated_at = now
            record.lease_token = None
            record.lease_expires_at = None
            record.next_retry_at = None

    def counts(self, *, now: datetime, stall_seconds: int) -> dict[str, int]:
        with self._lock:
            counts = {
                STATUS_PENDING: 0,
                STATUS_RETRYING: 0,
                STATUS_DELIVERED: 0,
                STATUS_DEAD_LETTER: 0,
            }
            for record in self._records.values():
                counts[record.status] += 1
            counts["stalled"] = len(self._stalled_locked(now, stall_seconds))
            return counts

    def _stalled_locked(self, now: datetime, threshold_seconds: int) -> list[_StoredEvent]:
        """Undelivered records older than the publication SLO window.

        Stall age is measured from creation, not from the last lease touch:
        a record the publisher keeps releasing during an outage is still
        violating the publication SLO and must page.
        """
        threshold = now - timedelta(seconds=threshold_seconds)
        return [
            record
            for record in self._records.values()
            if record.status in {STATUS_PENDING, STATUS_RETRYING} and record.created_at <= threshold
        ]

    def stalled(self, *, now: datetime, threshold_seconds: int) -> tuple[OutboxEvent, ...]:
        with self._lock:
            return tuple(record.event for record in self._stalled_locked(now, threshold_seconds))

    def record(self, event_id: str) -> OutboxLease | None:
        with self._lock:
            found = self._records.get(event_id)
            if found is None:
                return None
            return OutboxLease(
                found.event,
                found.lease_token or "",
                found.lease_expires_at or found.updated_at,
                found.attempts,
                found.status,
            )

    def delivery(self, event_id: str) -> BrokerDelivery | None:
        with self._lock:
            found = self._records.get(event_id)
            return found.delivery if found is not None else None

    def created_at(self, event_id: str) -> datetime | None:
        with self._lock:
            found = self._records.get(event_id)
            return found.created_at if found is not None else None

    def events(self, *, status: str | None = None) -> tuple[OutboxEvent, ...]:
        with self._lock:
            return tuple(
                record.event
                for record in sorted(
                    self._records.values(),
                    key=lambda item: (item.created_at, item.sequence),
                )
                if status is None or record.status == status
            )


@dataclass(frozen=True, slots=True)
class PublishOutcome:
    published: int
    duplicates: int
    released: int
    failed: int
    dead_lettered: int
    stalled: int
    pending: int
    oldest_pending_age_seconds: float

    @property
    def fully_drained(self) -> bool:
        return self.pending == 0


@dataclass(frozen=True, slots=True)
class OutboxPolicy:
    environment: str = "development"
    producer_id: str = "outbox-publisher"
    batch_limit: int = 500
    lease_seconds: int = 60
    max_attempts: int = 12
    retry_backoff_seconds: int = 30
    stall_seconds: int = 300


class OutboxPublisher:
    """Leases pending outbox records and publishes them with idempotence.

    Broker outages release the lease without consuming an attempt (an
    outage must not dead-letter the whole backlog); broker rejections
    consume attempts and dead-letter at ``max_attempts`` with the reason.
    """

    def __init__(
        self,
        store: OutboxStore,
        broker: EventBroker,
        *,
        clock: Callable[[], datetime],
        policy: OutboxPolicy | None = None,
    ) -> None:
        self._store = store
        self._broker = broker
        self._clock = clock
        self._policy = policy or OutboxPolicy()

    @property
    def policy(self) -> OutboxPolicy:
        return self._policy

    def publish_pending(self) -> PublishOutcome:
        policy = self._policy
        now = self._clock()
        leases = self._store.lease_pending(
            now=now, limit=policy.batch_limit, lease_seconds=policy.lease_seconds
        )
        published = duplicates = released = failed = dead_lettered = 0
        for lease in leases:
            event = lease.event
            try:
                delivery = self._broker.publish(
                    event.topic(policy.environment),
                    event.partition_key(),
                    event,
                    policy.producer_id,
                )
            except BrokerUnavailable as error:
                # Outage: return the record to the pool; attempts are not consumed.
                self._store.release(event.event_id, lease_token=lease.lease_token, now=now)
                released += 1
                del error
                continue
            except BrokerRejected as error:
                attempts = lease.attempts + 1
                if attempts >= policy.max_attempts:
                    self._store.dead_letter(
                        event.event_id,
                        lease_token=lease.lease_token,
                        reason=str(error),
                        now=now,
                    )
                    self._broker.dead_letter(
                        dead_letter_topic_name(policy.environment, event.domain), event, str(error)
                    )
                    dead_lettered += 1
                else:
                    self._record_failure(lease, str(error), now)
                    failed += 1
                continue
            duplicate = delivery.deduplicated
            self._store.complete(
                event.event_id,
                lease_token=lease.lease_token,
                delivery=delivery,
                now=now,
            )
            if duplicate:
                duplicates += 1
            else:
                published += 1
        return self._outcome(published, duplicates, released, failed, dead_lettered)

    def replay_backlog(self, *, max_batches: int = 1000) -> PublishOutcome:
        """Drain the backlog after an outage; stops when no progress remains."""
        if max_batches < 1:
            raise OutboxError("replay_batches_invalid")
        total = PublishOutcome(0, 0, 0, 0, 0, 0, 0, 0.0)
        for _ in range(max_batches):
            outcome = self.publish_pending()
            total = PublishOutcome(
                total.published + outcome.published,
                total.duplicates + outcome.duplicates,
                total.released + outcome.released,
                total.failed + outcome.failed,
                total.dead_lettered + outcome.dead_lettered,
                outcome.stalled,
                outcome.pending,
                outcome.oldest_pending_age_seconds,
            )
            if outcome.pending == 0 or (outcome.published == 0 and outcome.failed == 0):
                break
        return total

    def stalled_records(self) -> tuple[OutboxEvent, ...]:
        return self._store.stalled(now=self._clock(), threshold_seconds=self._policy.stall_seconds)

    def _record_failure(self, lease: OutboxLease, reason: str, now: datetime) -> int:
        return self._store.record_failure(
            lease.event.event_id,
            lease_token=lease.lease_token,
            reason=reason,
            now=now,
            next_retry_at=now + timedelta(seconds=self._policy.retry_backoff_seconds),
        )

    def _outcome(
        self,
        published: int,
        duplicates: int,
        released: int,
        failed: int,
        dead_lettered: int,
    ) -> PublishOutcome:
        now = self._clock()
        counts = self._store.counts(now=now, stall_seconds=self._policy.stall_seconds)
        pending_events = [
            *self._store.events(status=STATUS_PENDING),
            *self._store.events(status=STATUS_RETRYING),
        ]
        oldest_age = 0.0
        for event in pending_events:
            created_at = self._store.created_at(event.event_id)
            if created_at is None:
                continue
            age = (now - created_at).total_seconds()
            if age > oldest_age:
                oldest_age = age
        return PublishOutcome(
            published,
            duplicates,
            released,
            failed,
            dead_lettered,
            counts.get("stalled", 0),
            counts.get(STATUS_PENDING, 0) + counts.get(STATUS_RETRYING, 0),
            oldest_age,
        )


class OutboxStallDetector:
    """Daily job contract: detect records the publisher cannot make progress on."""

    def __init__(
        self,
        store: OutboxStore,
        *,
        clock: Callable[[], datetime],
        stall_seconds: int = 300,
    ) -> None:
        self._store = store
        self._clock = clock
        self._stall_seconds = stall_seconds

    def stalled(self) -> tuple[OutboxEvent, ...]:
        return self._store.stalled(now=self._clock(), threshold_seconds=self._stall_seconds)

    def report(self) -> dict[str, Any]:
        stalled = self.stalled()
        counts = self._store.counts(now=self._clock(), stall_seconds=self._stall_seconds)
        return {
            "stalled": len(stalled),
            "counts": counts,
            "stalled_event_ids": [event.event_id for event in stalled],
            "checked_at": self._clock().isoformat().replace("+00:00", "Z"),
        }


def commit_actions(
    *,
    studio_id: str,
    game_id: str,
    player_id: str | None,
    definition_digest: str,
    correlation_id: str,
    events: list[tuple[str, Mapping[str, Any]]],
    occurred_at: datetime,
    producer: str = "runtime",
    match_id: str | None = None,
    traceparent: str | None = None,
    causation_id: str | None = None,
    store: InMemoryOutboxStore,
) -> list[OutboxEvent]:
    """Enqueue committed events into the outbox inside the caller's transaction.

    This helper exists so the failure tests can drive the exact contract:
    state mutation and outbox inserts share one transaction, so a list of
    committed events either fully appears or fully disappears.
    """
    created: list[OutboxEvent] = []
    previous: str | None = causation_id
    for event_type, payload in events:
        event = OutboxEvent(
            new_uuid7(),
            event_type,
            occurred_at,
            producer,
            studio_id,
            game_id,
            player_id,
            definition_digest,
            correlation_id,
            dict(payload),
            causation_id=previous,
            traceparent=traceparent,
            match_id=match_id,
        )
        if not store.append(event, created_at=occurred_at):
            raise OutboxError("outbox_append_conflict")
        created.append(event)
        previous = event.event_id
    return created
