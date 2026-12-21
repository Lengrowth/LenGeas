"""Phase 11 balance/exploit corpus, defect catching, and signature tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from packages.simulation.corpus import (
    ADDITIONAL_SCENARIOS,
    REQUIRED_DEFECTS,
    CorpusError,
    Ed25519CorpusSigner,
    build_corpus_report,
    corpus_summary,
    verify_corpus_report,
)


def test_positive_corpus_covers_profiles_metrics_and_catches_every_defect() -> None:
    report = build_corpus_report()
    assert report.baseline_ok is True
    assert report.required_profiles_covered is True
    assert report.required_metrics_covered is True
    assert report.defects_caught is True
    assert report.verify() is True
    assert report.signed is False
    assert len(report.profiles) == 11
    scenario_map = {scenario.scenario_id: scenario for scenario in report.scenarios}
    for defect in REQUIRED_DEFECTS:
        assert defect in scenario_map
        scenario = scenario_map[defect]
        assert scenario.caught is True
        assert scenario.publication_blocked is True
        assert scenario.failing_assertions
        assert scenario.assertion_counts["fail"] >= 1
    for scenario_id in ADDITIONAL_SCENARIOS:
        assert scenario_id in scenario_map
        assert scenario_map[scenario_id].caught is True
    assert "exchange-cycle" in scenario_map
    assert "claim-loop" in scenario_map
    assert "offline-abuse" in scenario_map
    assert "paywall_detection" in report.progression_targets
    assert "state_size_growth" in report.progression_targets
    assert "milestone_completion_rate" in report.progression_targets
    assert len(report.report_digest) == 64
    assert corpus_summary(report)["defects_caught"] is True


def test_determinism_corpus_report_digest_is_reproducible() -> None:
    first = build_corpus_report(clock=lambda: datetime(2026, 1, 1, tzinfo=UTC))
    second = build_corpus_report(clock=lambda: datetime(2026, 1, 1, tzinfo=UTC))
    assert first.report_digest == second.report_digest
    assert first.as_dict() == second.as_dict()


def test_positive_ed25519_signed_corpus_report_verifies_and_tamper_fails() -> None:
    signer = Ed25519CorpusSigner.generate()
    report = build_corpus_report(signer=signer)
    assert report.signed is True
    assert report.signature_algorithm == "ed25519"
    assert report.public_key == signer.public_key_hex
    assert report.verify() is True
    serialized = report.as_dict()
    assert verify_corpus_report(serialized) is True
    tampered = json.loads(json.dumps(serialized))
    tampered["baseline_result_digest"] = "0" * 64
    assert verify_corpus_report(tampered) is False
    tampered_signature = json.loads(json.dumps(serialized))
    tampered_signature["signature"] = "00" * 64
    assert verify_corpus_report(tampered_signature) is False
    tampered_key = json.loads(json.dumps(serialized))
    tampered_key["public_key"] = Ed25519CorpusSigner.generate().public_key_hex
    assert verify_corpus_report(tampered_key) is False


def test_negative_corpus_validation_and_signer_errors() -> None:
    with pytest.raises(CorpusError, match="corpus_signer_key_invalid"):
        Ed25519CorpusSigner.from_private_bytes(b"short")
    with pytest.raises(CorpusError, match="corpus_profiles_incomplete"):
        from packages.simulation.corpus import default_corpus_spec

        spec = default_corpus_spec()
        from dataclasses import replace

        build_corpus_report(spec=replace(spec, profiles=spec.profiles[:2]))
    assert verify_corpus_report({"bad": "shape"}) is False
