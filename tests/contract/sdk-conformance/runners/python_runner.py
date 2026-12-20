"""Python SDK conformance runner: executes the neutral scenario byte-for-byte."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "packages" / "sdk-python"))
sys.path.insert(0, str(ROOT))

from lengeas_sdk import LenGeasClient  # noqa: E402


def _load_conformance_module() -> Any:
    import importlib.util

    module_path = ROOT / "tests" / "contract" / "sdk-conformance" / "sdk_conformance_api.py"
    spec = importlib.util.spec_from_file_location("sdk_conformance_api", module_path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load conformance module: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_conformance = _load_conformance_module()
create_conformance_app = _conformance.create_conformance_app
load_scenario = _conformance.load_scenario


class ScriptedTokenProvider:
    """Serves the primary credential until the challenge, then the refreshed one."""

    def __init__(self, primary: str, refreshed: str, switch_after: int) -> None:
        self._primary = primary
        self._refreshed = refreshed
        self._switch_after = switch_after
        self._calls = 0

    async def token(self) -> str:
        self._calls += 1
        if self._calls <= self._switch_after:
            return self._primary
        return self._refreshed


class AsgiTransport:
    """In-process transport over the scripted conformance FastAPI app."""

    def __init__(self, app: Any) -> None:
        self._client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://conformance.internal"
        )

    async def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: str | None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        response = await self._client.request(
            method,
            url,
            headers=headers,
            content=body.encode() if body is not None else None,
        )
        lowered = {key.lower(): value for key, value in response.headers.items()}
        try:
            payload: dict[str, Any] = response.json()
        except (ValueError, json.JSONDecodeError):
            payload = {}
        return response.status_code, lowered, payload


async def _noop_delay(delay_ms: int) -> None:
    return None


async def _direct(app: Any, method: str, path: str) -> dict[str, Any]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://conformance.internal"
    ) as client:
        response = await client.request(method, path)
        payload: dict[str, Any] = response.json()
        return payload


async def run_scenario() -> dict[str, Any]:
    """Reset, execute every scenario step through the SDK, and return the report."""
    scenario = load_scenario()
    app = create_conformance_app(scenario)
    report = await _direct(app, "GET", "/__conformance/report")
    challenge_token_call = int(report["challenge_token_call"])
    await _direct(app, "POST", "/__conformance/reset")
    client = LenGeasClient(
        AsgiTransport(app),
        ScriptedTokenProvider(
            scenario["tokens"]["primary"],
            scenario["tokens"]["refreshed"],
            challenge_token_call,
        ),
        sdk_version=scenario["sdk_version"],
        delayer=_noop_delay,
    )
    game_id = scenario["game_id"]
    player_id = scenario["player_id"]
    profile_id = scenario["game_profile_id"]
    idempotency = f"conformance-{scenario['scenario_id']}"
    for step in scenario["steps"]:
        operation = step["operation"]
        if operation == "negotiate_version":
            await client.negotiate_version()
        elif operation == "read_state":
            _, etag = await client.read_state(game_id, player_id)
            assert etag == '"state-v3"'
        elif operation == "read_state_stale_if_match":
            try:
                await client.read_state(game_id, player_id, if_match='"stale-v1"')
                raise AssertionError("stale If-Match must not succeed")
            except Exception as error:  # noqa: BLE001 - classified below
                assert "state_conflict" in str(error)
        elif operation in {
            "execute_action",
            "replay_action",
            "execute_conflict_action",
            "execute_retryable_action",
        }:
            try:
                receipt = await client.execute_action(
                    game_id,
                    player_id,
                    step["action_id"],
                    step.get("payload", {}),
                    idempotency_key=f"{idempotency}-{step['step']}",
                    game_profile_id=profile_id,
                )
                assert receipt["status"] == step.get("expected_receipt_status", "committed")
            except Exception as error:  # noqa: BLE001 - classified below
                assert step.get("expected_error_code", "") in str(error)
        elif operation == "paginate_items":
            items = await client.list_all_items(game_id, player_id)
            assert [item["item_id"] for item in items] == [
                "fixture_item_a",
                "fixture_item_b",
                "fixture_item_c",
            ]
        elif operation == "poll_operation":
            result = await client.poll_operation(game_id, player_id, "fixture-operation")
            assert result["status"] == step["expected_terminal_status"]
        elif operation == "token_refresh_read_state":
            state, _ = await client.read_state(game_id, player_id)
            assert state["state_version"] == step["expected_state_version"]
        elif operation == "read_missing_receipt":
            try:
                await client.read_receipt(game_id, player_id, "fixture-missing-receipt")
                raise AssertionError("missing receipt must not succeed")
            except Exception as error:  # noqa: BLE001 - classified below
                assert "resource_not_found" in str(error)
        else:
            raise SystemExit(f"unknown scenario operation: {operation}")
    return await _direct(app, "GET", "/__conformance/report")


def parity_mismatches(final: dict[str, Any]) -> list[dict[str, Any]]:
    """Compare observed request fingerprints against the expected sequence."""
    mismatches: list[dict[str, Any]] = []
    observed = final["observed"]
    expected = final["expected"]
    for index in range(max(len(observed), len(expected))):
        got = observed[index] if index < len(observed) else None
        want = expected[index] if index < len(expected) else None
        if got != want:
            mismatches.append({"index": index, "observed": got, "expected": want})
    return mismatches


def main() -> int:
    final = asyncio.run(run_scenario())
    mismatches = parity_mismatches(final)
    print(
        json.dumps(
            {
                "language": "python",
                "scenario_id": final["scenario_id"],
                "status": "pass" if not mismatches else "fail",
                "observed_requests": len(final["observed"]),
                "expected_requests": len(final["expected"]),
                "mismatches": mismatches,
            },
            sort_keys=True,
        )
    )
    return 0 if not mismatches else 1


if __name__ == "__main__":
    raise SystemExit(main())
