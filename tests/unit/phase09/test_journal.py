from __future__ import annotations

import pytest

from packages.domain.journal import (
    JournalEntry,
    compress_journal,
    decompress_journal,
    entry_signature,
    make_device_signer,
    make_device_verifier,
    validate_journal,
)
from packages.domain.saves import SaveError

DEFINITION = "a" * 64
ENGINE = "1.0.0"
SECRET = "device-secret-1"
SIGNER = make_device_signer(SECRET)
VERIFIER = make_device_verifier(SECRET)


def entry(sequence: int, *, result_digest: str = "", signer=SIGNER) -> JournalEntry:
    prior = "p" if sequence == 1 else f"r{sequence - 1}"
    result = result_digest or f"r{sequence}"
    base = JournalEntry(
        sequence,
        f"action_{sequence}",
        {"input": sequence},
        prior,
        result,
        "2026-12-20T12:00:00Z",
        DEFINITION,
        ENGINE,
        sequence * 7,
    )
    return JournalEntry(
        base.sequence,
        base.action_id,
        base.payload,
        base.prior_digest,
        base.result_digest,
        base.logical_time,
        base.definition_digest,
        base.engine_version,
        base.seed,
        entry_signature(base, signer),
    )


def test_signed_entry_verifies_against_its_device() -> None:
    journal_entry = entry(1)
    assert VERIFIER(journal_entry)


def test_stolen_key_fails_verification() -> None:
    other_verifier = make_device_verifier("another-device-secret")
    assert not other_verifier(entry(1))


def test_altered_entry_fails_verification() -> None:
    journal_entry = entry(1)
    altered = JournalEntry(
        journal_entry.sequence,
        journal_entry.action_id,
        {"input": 999},
        journal_entry.prior_digest,
        journal_entry.result_digest,
        journal_entry.logical_time,
        journal_entry.definition_digest,
        journal_entry.engine_version,
        journal_entry.seed,
        journal_entry.device_signature,
    )
    assert not VERIFIER(altered)


def test_journal_compression_round_trips_bytes() -> None:
    entries = tuple(entry(sequence) for sequence in range(1, 4))
    blob = compress_journal(entries)
    restored = decompress_journal(blob)
    assert restored == entries


def test_corrupt_journal_blob_is_rejected() -> None:
    with pytest.raises(SaveError, match="journal_corrupt"):
        decompress_journal(b"not-zlib-at-all")


def test_sequence_validation_detects_gaps_and_repeats() -> None:
    entries = (entry(1), entry(3))
    rejections = validate_journal(
        entries,
        expected_start_sequence=1,
        device_verifier=VERIFIER,
        expected_definition_digest=DEFINITION,
        expected_engine_version=ENGINE,
    )
    assert any("journal_sequence_gap" in code for code in rejections)


def test_chain_break_detected() -> None:
    from packages.domain.journal import JournalEntry

    good = entry(1)
    broken = JournalEntry(
        2,
        "action_2",
        {"input": 2},
        "wrong-prior-digest",
        "r2",
        "2026-12-20T12:00:00Z",
        DEFINITION,
        ENGINE,
        14,
        entry_signature(
            JournalEntry(
                2,
                "action_2",
                {"input": 2},
                "wrong-prior-digest",
                "r2",
                "2026-12-20T12:00:00Z",
                DEFINITION,
                ENGINE,
                14,
            ),
            SIGNER,
        ),
    )
    rejections = validate_journal(
        (good, broken),
        expected_start_sequence=1,
        device_verifier=VERIFIER,
        expected_definition_digest=DEFINITION,
        expected_engine_version=ENGINE,
    )
    assert any("journal_chain_break" in code for code in rejections)


def test_definition_and_engine_mismatch_detected() -> None:
    stale = entry(1)
    rejections = validate_journal(
        (stale,),
        expected_start_sequence=1,
        device_verifier=VERIFIER,
        expected_definition_digest="b" * 64,
        expected_engine_version="9.9.9",
    )
    assert any("definition_mismatch" in code for code in rejections)
    assert any("engine_mismatch" in code for code in rejections)


def test_invalid_signature_detected() -> None:
    forged = entry(1, signer=make_device_signer("forged"))
    rejections = validate_journal(
        (forged,),
        expected_start_sequence=1,
        device_verifier=VERIFIER,
        expected_definition_digest=DEFINITION,
        expected_engine_version=ENGINE,
    )
    assert any("device_signature_invalid" in code for code in rejections)


def test_valid_journal_produces_no_rejections() -> None:
    entries = tuple(entry(sequence) for sequence in range(1, 5))
    rejections = validate_journal(
        entries,
        expected_start_sequence=1,
        device_verifier=VERIFIER,
        expected_definition_digest=DEFINITION,
        expected_engine_version=ENGINE,
    )
    assert rejections == ()


def test_entry_sequence_must_be_positive() -> None:
    with pytest.raises(SaveError, match="journal_sequence_invalid"):
        JournalEntry(0, "action", {}, "p", "r", "t", DEFINITION, ENGINE, 1)
    with pytest.raises(SaveError, match="journal_action_required"):
        JournalEntry(1, "", {}, "p", "r", "t", DEFINITION, ENGINE, 1)
