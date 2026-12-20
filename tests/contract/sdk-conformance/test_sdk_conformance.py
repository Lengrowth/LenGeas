"""SDK conformance parity gate: one scenario through every available SDK."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.dev.sdk_conformance import run_languages

SCENARIO_PATH = (
    Path(__file__).resolve().parents[3]
    / "tests"
    / "contract"
    / "sdk-conformance"
    / "scenarios.json"
)
ALL_LANGUAGES = ["python", "typescript", "csharp", "kotlin", "swift"]
REQUIRED_LANGUAGES = ["python", "typescript"]


def test_scenario_file_is_schema_valid_and_neutral() -> None:
    from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

    schema_path = (
        Path(__file__).resolve().parents[3]
        / "packages"
        / "schemas"
        / "sdk"
        / "v1"
        / "sdk-conformance-scenario.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    scenario = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))
    errors = list(Draft202012Validator(schema).iter_errors(scenario))
    assert not errors, errors[0].message if errors else "unexpected schema error"


def test_required_sdks_pass_the_neutral_scenario() -> None:
    report = run_languages(ALL_LANGUAGES, required=REQUIRED_LANGUAGES)
    results = report["results"]
    assert results["python"]["status"] == "pass", results["python"]
    assert results["typescript"]["status"] == "pass", results["typescript"]
    for language in {"csharp", "kotlin", "swift"}:
        status = results[language]["status"]
        if status == "fail":
            pytest.fail(f"{language} SDK conformance failed: {results[language]}")
        assert status in {"pass", "unavailable"}, status


def test_scenario_covers_documented_sdk_surface() -> None:
    scenario = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))
    operations = {step["operation"] for step in scenario["steps"]}
    assert {
        "negotiate_version",
        "read_state",
        "read_state_stale_if_match",
        "execute_action",
        "replay_action",
        "execute_conflict_action",
        "execute_retryable_action",
        "paginate_items",
        "poll_operation",
        "token_refresh_read_state",
        "read_missing_receipt",
    } <= operations
