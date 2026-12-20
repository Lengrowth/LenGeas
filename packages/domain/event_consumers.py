"""Event consumers: inbox dedupe, projections, retries, poison handling.

Consumers subscribe to the MSK topics declared in the event catalog. The
inbox is keyed by consumer and event ID and is recorded *before* any side
effect, so at-least-once delivery plus consumer crashes can never apply a
side effect twice. Ordering matters only inside one partition key;
consumers tolerate duplicates and reorderings across keys.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from packages.domain.event_catalog import EventCatalogError, validate_payload
from packages.domain.event_catalog import load_catalog as _load_default_catalog
from packages.domain.event_delivery import ConsumerInbox
from packages.domain.ids import new_uuid7
from packages.domain.outbox import OutboxEvent
from packages.runtime.src.lengeas_runtime.events import InboxKey

ConsumerHandler = Callable[[Mapping[str, Any]], Any]


class ConsumerError(ValueError):
    """A consumer operation violated its inbox, routing, or handling contract."""


@dataclass(frozen=True, slots=True)
class ConsumedRecord:
    """One broker record as handed to a consumer group."""

    topic: str
    partition: int
    offset: int
    envelope: Mapping[str, Any]
    key: str = ""


@dataclass(frozen=True, slots=True)
class ConsumerPolicy:
    max_retries: int = 5
    retry_backoff_seconds: int = 0
    commit_duplicates: bool = True


@dataclass(frozen=True, slots=True)
class ConsumerOutcome:
    processed: int
    duplicates: int
    dead_lettered: int
    retries: int
    committed: int


@dataclass(frozen=True, slots=True)
class DeadLetterEntry:
    entry_id: str
    consumer: str
    topic: str
    event_id: str
    event_type: str
    reason: str
    envelope: Mapping[str, Any]


class InMemoryDeadLetterSink:
    """Thread-safe dead-letter capture used by tests and local operation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: list[DeadLetterEntry] = []

    def record(self, entry: DeadLetterEntry) -> None:
        with self._lock:
            self._entries.append(entry)

    def entries(self) -> tuple[DeadLetterEntry, ...]:
        with self._lock:
            return tuple(self._entries)

    def for_event(self, event_id: str) -> tuple[DeadLetterEntry, ...]:
        with self._lock:
            return tuple(entry for entry in self._entries if entry.event_id == event_id)


def _dead_letter_topic(topic: str) -> str:
    # lengeas.<environment>.<domain>.v1 -> lengeas.<environment>.<domain>.dlq.v1
    parts = topic.rsplit(".", 1)
    return f"{parts[0]}.dlq.v1" if parts[0] != topic else f"{topic}.dlq.v1"


class EventConsumer:
    """One consumer group worker applying inbox-deduplicated side effects."""

    def __init__(
        self,
        *,
        name: str,
        inbox: ConsumerInbox,
        handlers: Mapping[str, ConsumerHandler],
        dead_letters: InMemoryDeadLetterSink,
        policy: ConsumerPolicy | None = None,
        catalog: Any | None = None,
    ) -> None:
        if not name:
            raise ConsumerError("consumer_name_required")
        if not handlers:
            raise ConsumerError("consumer_handlers_required")
        self._name = name
        self._inbox = inbox
        self._handlers = dict(handlers)
        self._dead_letters = dead_letters
        self._policy = policy or ConsumerPolicy()
        self._catalog = catalog if catalog is not None else _load_default_catalog()
        self._handled_types = frozenset(handlers)

    @property
    def name(self) -> str:
        return self._name

    @property
    def handled_types(self) -> frozenset[str]:
        return self._handled_types

    def _classify(self, record: ConsumedRecord) -> tuple[str, int]:
        """Return ('processed'|'duplicate'|'dead_letter', retries used)."""
        envelope = record.envelope
        event_id = str(envelope.get("event_id", ""))
        event_type = str(envelope.get("type", ""))
        if not event_id or not event_type:
            return self._dead_letter(record, "envelope_identity_missing"), 0
        try:
            entry = self._catalog.event(event_type)
            validate_payload(entry, dict(envelope.get("payload", {})))
        except EventCatalogError as error:
            return self._dead_letter(record, f"catalog_violation:{error}"), 0
        if event_type not in self._handlers:
            return self._dead_letter(record, "consumer_handler_not_registered"), 0
        if not self._inbox.record_once(InboxKey(self._name, event_id)):
            return "duplicate", 0
        handler = self._handlers[event_type]
        failures = 0
        while True:
            try:
                handler(envelope)
                return "processed", failures
            except Exception as error:  # noqa: BLE001 - poison isolation boundary
                failures += 1
                if failures > self._policy.max_retries:
                    return (
                        self._dead_letter(record, f"handler_failed:{type(error).__name__}:{error}"),
                        failures - 1,
                    )

    def _dead_letter(self, record: ConsumedRecord, reason: str) -> str:
        entry = DeadLetterEntry(
            new_uuid7(),
            self._name,
            _dead_letter_topic(record.topic),
            str(record.envelope.get("event_id", "")),
            str(record.envelope.get("type", "")),
            reason,
            record.envelope,
        )
        self._dead_letters.record(entry)
        return "dead_letter"

    def process(self, records: Iterable[ConsumedRecord]) -> ConsumerOutcome:
        processed = duplicates = dead_lettered = retries = committed = 0
        for record in records:
            result, used_retries = self._classify(record)
            if result == "processed":
                processed += 1
            elif result == "duplicate":
                duplicates += 1
            else:
                dead_lettered += 1
            retries += used_retries
            committed += 1
        return ConsumerOutcome(processed, duplicates, dead_lettered, retries, committed)


class InMemoryProjectionStore:
    """Thread-safe projection state keyed by (consumer, subject)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._projections: dict[tuple[str, str], dict[str, Any]] = {}
        self._versions: dict[tuple[str, str], int] = {}

    def write(self, consumer: str, subject: str, projection: Mapping[str, Any]) -> int:
        key = (consumer, subject)
        with self._lock:
            self._versions[key] = self._versions.get(key, 0) + 1
            self._projections[key] = dict(projection)
            return self._versions[key]

    def read(self, consumer: str, subject: str) -> dict[str, Any] | None:
        with self._lock:
            found = self._projections.get((consumer, subject))
            return dict(found) if found is not None else None

    def version(self, consumer: str, subject: str) -> int:
        with self._lock:
            return self._versions.get((consumer, subject), 0)

    def keys(self) -> tuple[tuple[str, str], ...]:
        with self._lock:
            return tuple(sorted(self._projections))


class QuestProjectionConsumer:
    """Project quest.* events into per-player quest projections.

    Replay-safe: projections are pure folds over the ordered per-player
    quest event history, so rebuilding from the stream (or replaying a
    duplicate) converges to the same projection bytes.
    """

    def __init__(
        self, store: InMemoryProjectionStore, *, consumer: str = "quest-projector"
    ) -> None:
        self._store = store
        self._consumer = consumer
        self._history: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def handler(self) -> ConsumerHandler:
        def apply(envelope: Mapping[str, Any]) -> None:
            self.apply_event(envelope)

        return apply

    def apply_event(self, envelope: Mapping[str, Any]) -> None:
        from packages.domain.quests import quest_projection_from_events

        player_id = str(envelope.get("player_id", ""))
        if not player_id:
            raise ConsumerError("quest_event_player_required")
        event = {
            "type": str(envelope.get("type", "")),
            "quest_id": str(envelope.get("subject_id", "")),
            "occurred_at": str(envelope.get("occurred_at", "")),
            **dict(envelope.get("payload", {})),
        }
        with self._lock:
            self._history.setdefault(player_id, []).append(event)
            projections = quest_projection_from_events(self._history[player_id])
        game_id = str(envelope.get("game_id", ""))
        for quest_id, projection in projections.items():
            self._store.write(self._consumer, f"{game_id}:{player_id}:{quest_id}", projection)

    def projection(self, game_id: str, player_id: str, quest_id: str) -> dict[str, Any] | None:
        return self._store.read(self._consumer, f"{game_id}:{player_id}:{quest_id}")


class AchievementProjectionConsumer:
    """Project achievement.* events into per-player achievement projections."""

    def __init__(
        self,
        store: InMemoryProjectionStore,
        *,
        consumer: str = "achievement-projector",
    ) -> None:
        self._store = store
        self._consumer = consumer
        self._history: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def handler(self) -> ConsumerHandler:
        def apply(envelope: Mapping[str, Any]) -> None:
            self.apply_event(envelope)

        return apply

    def apply_event(self, envelope: Mapping[str, Any]) -> None:
        player_id = str(envelope.get("player_id", ""))
        if not player_id:
            raise ConsumerError("achievement_event_player_required")
        with self._lock:
            self._history.setdefault(player_id, []).append(
                {
                    "type": str(envelope.get("type", "")),
                    "achievement_id": str(envelope.get("subject_id", "")),
                    "occurred_at": str(envelope.get("occurred_at", "")),
                    **dict(envelope.get("payload", {})),
                }
            )
            history = list(self._history[player_id])
        subject = str(envelope.get("subject_id", ""))
        progress = 0
        unlocked = False
        times_unlocked = 0
        for event in history:
            if event.get("achievement_id") != subject:
                continue
            if event["type"] == "achievement.progressed.v1":
                progress = max(progress, int(event.get("progress", 0)))
            elif event["type"] == "achievement.unlocked.v1":
                unlocked = True
                times_unlocked = int(event.get("times_unlocked", 1))
        projection = {
            "achievement_id": subject,
            "progress": progress,
            "unlocked": unlocked,
            "times_unlocked": times_unlocked,
        }
        game_id = str(envelope.get("game_id", ""))
        self._store.write(self._consumer, f"{game_id}:{player_id}:{subject}", projection)

    def projection(
        self, game_id: str, player_id: str, achievement_id: str
    ) -> dict[str, Any] | None:
        return self._store.read(self._consumer, f"{game_id}:{player_id}:{achievement_id}")


def causation_for(envelope: Mapping[str, Any]) -> dict[str, str | None]:
    """Derive the causation context a follow-up event must inherit."""
    return {
        "causation_id": str(envelope.get("event_id", "")) or None,
        "correlation_id": str(envelope.get("correlation_id", "")) or None,
    }


def records_from_events(
    events: Iterable[OutboxEvent],
    *,
    environment: str = "development",
    keys: Mapping[str, str] | None = None,
) -> list[ConsumedRecord]:
    """Materialize broker records for committed events (test/local helper)."""
    records: list[ConsumedRecord] = []
    for event in events:
        topic = event.topic(environment)
        records.append(
            ConsumedRecord(
                topic,
                0,
                len(records),
                event.envelope(),
                keys.get(event.event_id, event.partition_key()) if keys else event.partition_key(),
            )
        )
    return records
