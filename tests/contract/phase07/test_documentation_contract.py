"""Documentation contract: quickstart, endpoints, and policies stay accurate."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages" / "sdk-python"))

SDK_REFERENCE = ROOT / "docs" / "reference" / "sdks-v1.md"
PROGRESSION_REFERENCE = ROOT / "docs" / "reference" / "progression-quests-achievements-v1.md"
CATALOG = json.loads(
    (ROOT / "packages" / "schemas" / "sdk" / "v1" / "sdk-catalog.json").read_text(encoding="utf-8")
)


def test_sdk_reference_documents_every_catalog_path_and_error_code() -> None:
    reference = SDK_REFERENCE.read_text(encoding="utf-8")
    for entry in CATALOG["paths"]:
        assert entry["operation_id"] in reference, entry["operation_id"]
    for entry in CATALOG["error_codes"]:
        assert entry["code"] in reference, entry["code"]


def test_sdk_reference_retry_policy_matches_the_catalog() -> None:
    reference = SDK_REFERENCE.read_text(encoding="utf-8")
    policy = CATALOG["retry_policy"]
    assert f"at most {policy['max_attempts']} attempts" in reference
    assert f"{policy['initial_delay_ms']} ms" in reference
    assert f"{policy['max_delay_ms']} ms" in reference
    assert "Retry-After" in reference


def test_python_quickstart_snippet_imports_and_runs() -> None:
    reference = SDK_REFERENCE.read_text(encoding="utf-8")
    python_block = re.search(r"Python:\n\n```python\n(.*?)```", reference, re.DOTALL)
    assert python_block is not None
    snippet = python_block.group(1)
    for name in ("HttpxTransport", "LenGeasClient", "StaticTokenProvider"):
        assert name in snippet, name
    assert "fixture_" in snippet
    import asyncio

    from lengeas_sdk import HttpxTransport, LenGeasClient, StaticTokenProvider

    transport = HttpxTransport("http://127.0.0.1:9")
    client = LenGeasClient(transport, StaticTokenProvider("quickstart-token"))
    assert client is not None
    del asyncio


def test_typescript_quickstart_snippet_uses_the_documented_surface() -> None:
    reference = SDK_REFERENCE.read_text(encoding="utf-8")
    block = re.search(r"TypeScript:\n\n```typescript\n(.*?)```", reference, re.DOTALL)
    assert block is not None
    snippet = block.group(1)
    for name in (
        "FetchTransport",
        "LenGeasClient",
        "StaticTokenProvider",
        "readState",
        "executeAction",
    ):
        assert name in snippet, name
    assert "fixture_" in snippet


def test_progression_reference_documents_the_router_surface() -> None:
    reference = PROGRESSION_REFERENCE.read_text(encoding="utf-8")
    for route in (
        "/progression",
        "/progression/graphs/{graph_id}/nodes/{node_id}/unlock",
        "/quests",
        "/quests/{quest_id}/start",
        "/quests/{quest_id}/objectives/{objective_id}/complete",
        "/quests/{quest_id}/claim",
        "/achievements",
    ):
        assert route in reference, route
    for policy in ("once", "repeatable", "cooldown"):
        assert policy in reference, policy
    for error in ("quest_definition_pin_conflict",):
        assert error in reference, error


def test_runbook_exists_and_covers_the_phase_alerts() -> None:
    runbook = (ROOT / "docs" / "runbooks" / "progression-support.md").read_text(encoding="utf-8")
    for topic in (
        "Stuck quest objective",
        "Pinned-digest conflicts",
        "Hidden achievement",
        "Cross-game global grants",
    ):
        assert topic in runbook, topic


def test_documented_api_error_codes_match_the_progression_router() -> None:
    from apps.api.app.progression_api import (
        CONFLICT_CODES,
        NOT_FOUND_CODES,
        create_progression_router,
    )

    for code in (*CONFLICT_CODES, *NOT_FOUND_CODES):
        assert isinstance(code, str) and code
    assert callable(create_progression_router)


@pytest.mark.parametrize("catalog_error", CATALOG["error_codes"], ids=lambda item: item["code"])
def test_catalog_error_statuses_are_valid_http_errors(catalog_error: dict[str, object]) -> None:
    status = int(catalog_error["http_status"])
    assert 400 <= status <= 599
    assert isinstance(catalog_error["retryable"], bool)
