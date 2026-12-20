"""Client action journals: sequences, digests, device signatures, and storage."""

from __future__ import annotations

import hashlib
import threading
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from packages.domain.saves import MAX_JOURNAL_BYTES, SaveError

MAX_JOURNAL_ENTRIES = 5_000
DeviceSigner = Callable[[bytes], str]


def _canonical(value: Mapping[str, Any]) -> bytes:
    import json

    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """One locally approved client action with its integrity chain."""

    sequence: int
    action_id: str
    payload: Mapping[str, Any]
    prior_digest: str
    result_digest: str
    logical_time: str
    definition_digest: str
    engine_version: str
    seed: int
    device_signature: str = ""

    def __post_init__(self) -> None:
        if self.sequence < 1:
            raise SaveError("journal_sequence_invalid")
        if not self.action_id:
            raise SaveError("journal_action_required")


def entry_signature(entry: JournalEntry, signer: DeviceSigner) -> str:
    """Sign the canonical entry bytes without the signature field itself."""
    payload = {
        "sequence": entry.sequence,
        "action_id": entry.action_id,
        "payload": dict(entry.payload),
        "prior_digest": entry.prior_digest,
        "result_digest": entry.result_digest,
        "logical_time": entry.logical_time,
        "definition_digest": entry.definition_digest,
        "engine_version": entry.engine_version,
        "seed": entry.seed,
    }
    return signer(_canonical(payload))


def compress_journal(entries: tuple[JournalEntry, ...]) -> bytes:
    """Deterministic compressed journal bytes for transport."""
    payload = [
        {
            "sequence": entry.sequence,
            "action_id": entry.action_id,
            "payload": dict(entry.payload),
            "prior_digest": entry.prior_digest,
            "result_digest": entry.result_digest,
            "logical_time": entry.logical_time,
            "definition_digest": entry.definition_digest,
            "engine_version": entry.engine_version,
            "seed": entry.seed,
            "device_signature": entry.device_signature,
        }
        for entry in entries
    ]
    encoded = _canonical({"entries": payload})
    if len(encoded) > MAX_JOURNAL_BYTES:
        raise SaveError("journal_too_large")
    return zlib.compress(encoded, level=9)


def decompress_journal(blob: bytes) -> tuple[JournalEntry, ...]:
    try:
        decoded = zlib.decompress(blob)
    except zlib.error as error:
        raise SaveError("journal_corrupt") from error
    import json

    parsed = json.loads(decoded)
    entries = parsed.get("entries", []) if isinstance(parsed, dict) else []
    if not isinstance(entries, list):
        raise SaveError("journal_entries_invalid")
    if len(entries) > MAX_JOURNAL_ENTRIES:
        raise SaveError("journal_too_large")
    return tuple(
        JournalEntry(
            int(item["sequence"]),
            str(item["action_id"]),
            dict(item.get("payload", {})),
            str(item["prior_digest"]),
            str(item["result_digest"]),
            str(item["logical_time"]),
            str(item["definition_digest"]),
            str(item["engine_version"]),
            int(item["seed"]),
            str(item.get("device_signature", "")),
        )
        for item in entries
    )


def validate_journal(
    entries: tuple[JournalEntry, ...],
    *,
    expected_start_sequence: int,
    device_verifier: Callable[[JournalEntry], bool],
    expected_definition_digest: str,
    expected_engine_version: str,
) -> tuple[str, ...]:
    """Validate order, chain, signature, and definition; return rejection codes."""
    if not entries:
        return ()
    rejections: list[str] = []
    previous_result = ""
    for index, entry in enumerate(entries):
        if entry.sequence != expected_start_sequence + index:
            rejections.append(f"journal_sequence_gap:{entry.sequence}")
        if index > 0 and entry.prior_digest != previous_result:
            rejections.append(f"journal_chain_break:{entry.sequence}")
        if not device_verifier(entry):
            rejections.append(f"device_signature_invalid:{entry.sequence}")
        if entry.definition_digest != expected_definition_digest:
            rejections.append(f"definition_mismatch:{entry.sequence}")
        if entry.engine_version != expected_engine_version:
            rejections.append(f"engine_mismatch:{entry.sequence}")
        previous_result = entry.result_digest
    return tuple(rejections)


class InMemoryJournalStore:
    """Per-device journal persistence used by SDK parity and sync tests."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._journals: dict[tuple[str, str, str, str], list[JournalEntry]] = {}
        self._accepted_sequences: dict[tuple[str, str, str, str], int] = {}

    @staticmethod
    def _key(
        studio_id: str, game_id: str, player_id: str, device_id: str
    ) -> tuple[str, str, str, str]:
        return (studio_id, game_id, player_id, device_id)

    def append(self, key: tuple[str, str, str, str], entry: JournalEntry) -> None:
        with self._lock:
            journal = self._journals.setdefault(key, [])
            if journal and journal[-1].sequence >= entry.sequence:
                raise SaveError("journal_sequence_not_monotonic")
            journal.append(entry)

    def journal(self, key: tuple[str, str, str, str]) -> tuple[JournalEntry, ...]:
        with self._lock:
            return tuple(self._journals.get(key, ()))

    def record_accepted(self, key: tuple[str, str, str, str], sequence: int) -> None:
        with self._lock:
            current = self._accepted_sequences.get(key, 0)
            if sequence > current:
                self._accepted_sequences[key] = sequence

    def accepted_sequence(self, key: tuple[str, str, str, str]) -> int:
        with self._lock:
            return self._accepted_sequences.get(key, 0)


def make_device_signer(device_secret: str) -> DeviceSigner:
    """Deterministic HMAC-SHA256 signer bound to one device secret."""

    import hmac

    def sign(payload: bytes) -> str:
        return hmac.new(device_secret.encode(), payload, hashlib.sha256).hexdigest()

    return sign


def make_device_verifier(device_secret: str) -> Callable[[JournalEntry], bool]:
    """Verify journal entries against one device secret."""
    import hmac

    signer = make_device_signer(device_secret)

    def verify(entry: JournalEntry) -> bool:
        return hmac.compare_digest(entry_signature(entry, signer), entry.device_signature)

    return verify
