"""Offline journal primitives for offline-first action queuing."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any


class JournalError(ValueError):
    """An offline journal operation violated its append-only contract."""


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """One queued client action waiting for durable server execution."""

    journal_id: str
    action_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    idempotency_key: str = ""
    created_at: str = ""
    status: str = "pending"

    def __post_init__(self) -> None:
        if not self.journal_id or not self.action_id:
            raise JournalError("journal_entry_invalid")
        if self.status not in {"pending", "committed", "failed"}:
            raise JournalError("journal_status_invalid")
        if not self.created_at:
            object.__setattr__(self, "created_at", datetime.now(UTC).isoformat())
        if not self.idempotency_key:
            object.__setattr__(self, "idempotency_key", f"journal:{self.journal_id}")


class OfflineJournal:
    """Append-only local journal; committed entries are never rewritten."""

    def __init__(self) -> None:
        self._entries: dict[str, JournalEntry] = {}
        self._order: list[str] = []

    def append(self, entry: JournalEntry) -> None:
        if entry.journal_id in self._entries:
            raise JournalError("journal_entry_duplicate")
        self._entries[entry.journal_id] = entry
        self._order.append(entry.journal_id)

    def pending(self) -> tuple[JournalEntry, ...]:
        return tuple(
            self._entries[key] for key in self._order if self._entries[key].status == "pending"
        )

    def mark(self, journal_id: str, status: str) -> JournalEntry:
        entry = self._entries.get(journal_id)
        if entry is None:
            raise JournalError("journal_entry_not_found")
        if entry.status != "pending":
            raise JournalError("journal_entry_not_pending")
        updated = JournalEntry(
            entry.journal_id,
            entry.action_id,
            dict(entry.payload),
            entry.idempotency_key,
            entry.created_at,
            status,
        )
        self._entries[journal_id] = updated
        return updated

    def entries(self) -> tuple[JournalEntry, ...]:
        return tuple(self._entries[key] for key in self._order)

    def serialize(self) -> str:
        return json.dumps([asdict(entry) for entry in self.entries()], sort_keys=True)

    def load(self, payload: str) -> None:
        rows = json.loads(payload)
        if not isinstance(rows, list):
            raise JournalError("journal_payload_invalid")
        for row in rows:
            self.append(JournalEntry(**row))
