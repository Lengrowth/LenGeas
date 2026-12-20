"""Deterministic SDK testing API: the same scenarios run through every SDK.

The server scripts every response from the language-neutral scenario file and
records one request fingerprint log. Runners reset, execute the scenario
through their SDK, fetch the report, and compare observed against expected
fingerprints, so serialization bytes, headers, retry behavior, cursor handling,
token refresh, and idempotency are verified byte-for-byte across SDKs.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

SCENARIO_PATH = (
    Path(__file__).resolve().parents[3]
    / "tests"
    / "contract"
    / "sdk-conformance"
    / "scenarios.json"
)


def load_scenario() -> dict[str, Any]:
    scenario: dict[str, Any] = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))
    return scenario


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def create_conformance_app(scenario: dict[str, Any]) -> FastAPI:
    app = FastAPI(title="LenGeas SDK Conformance API", version="1.0.0")
    state: dict[str, Any] = {
        "requests": [],
        "state_attempts": 0,
        "retry_attempts": {},
        "receipts": {},
        "polls": {},
    }

    def record(request: Request, body: bytes) -> None:
        token = request.headers.get("authorization", "")
        entry = {
            "method": request.method,
            "path": request.url.path,
            "query": request.url.query,
            "idempotency_key": request.headers.get("idempotency-key", ""),
            "if_match": request.headers.get("if-match", ""),
            "sdk_version": request.headers.get("x-lengeas-sdk-version", ""),
            "api_version_header": request.headers.get("x-lengeas-api-version", ""),
            "auth_digest": hashlib.sha256(token.encode()).hexdigest()[:16],
            "body_digest": hashlib.sha256(body).hexdigest()[:16],
        }
        state["requests"].append(entry)

    def error(
        code: str, message: str, retryable: bool, request_id: str = "req-conformance"
    ) -> dict[str, Any]:
        return {
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id,
                "details": [],
                "retryable": retryable,
            }
        }

    def auth_ok(request: Request) -> bool:
        token = request.headers.get("authorization", "")
        primary = f"Bearer {scenario['tokens']['primary']}"
        refreshed = f"Bearer {scenario['tokens']['refreshed']}"
        if token == refreshed:
            return True
        if token == primary:
            return not state.get("primary_challenge", False)
        return False

    @app.post("/__conformance/reset")
    async def reset() -> dict[str, str]:
        state["requests"] = []
        state["state_attempts"] = 0
        state["retry_attempts"] = {}
        state["receipts"] = {}
        state["polls"] = {}
        state["primary_challenge"] = False
        return {"status": "reset"}

    @app.get("/__conformance/report")
    async def report() -> dict[str, Any]:
        challenge = challenge_parameters(scenario)
        return {
            "scenario_id": scenario["scenario_id"],
            "observed": state["requests"],
            "expected": expected_request_log(scenario),
            "challenge_state_attempt": challenge["state_attempt"],
            "challenge_token_call": challenge["token_call"],
            "receipts": dict(state["receipts"]),
        }

    @app.get("/api/v1/version")
    async def version(request: Request) -> dict[str, str]:
        record(request, b"")
        return {"api_version": scenario["api_version"]}

    @app.get("/api/v1/games/{game_id}/players/{player_id}/state")
    async def read_state(game_id: str, player_id: str, request: Request) -> JSONResponse:
        body = b""
        record(request, body)
        challenge = challenge_parameters(scenario)
        state["state_attempts"] = int(state["state_attempts"]) + 1
        token = request.headers.get("authorization", "")
        if (
            token == f"Bearer {scenario['tokens']['primary']}"
            and int(state["state_attempts"]) >= challenge["state_attempt"]
        ):
            state["primary_challenge"] = True
        if not auth_ok(request):
            return JSONResponse(error("authentication_required", "Session expired.", True), 401)
        if request.headers.get("if-match", "") and request.headers.get("if-match") != '"state-v3"':
            return JSONResponse(
                error("state_conflict", "The observed state version is stale.", False), 409
            )
        return JSONResponse(
            {
                "state_version": 3,
                "namespaces": {"fixture": {"value": 3}},
                "additive_future_field": {"tolerated": True},
            },
            headers={"ETag": '"state-v3"'},
        )

    @app.post("/api/v1/games/{game_id}/players/{player_id}/actions/{action_id}")
    async def execute_action(
        game_id: str, player_id: str, action_id: str, request: Request
    ) -> JSONResponse:
        body = await request.body()
        record(request, body)
        if not auth_ok(request):
            return JSONResponse(error("authentication_required", "Session expired.", True), 401)
        idempotency_key = request.headers.get("idempotency-key", "")
        if not idempotency_key:
            return JSONResponse(
                error("validation_failed", "Idempotency-Key is required.", False), 422
            )
        if action_id == "fixture_conflict":
            return JSONResponse(
                error("state_conflict", "The observed state version is stale.", False), 409
            )
        if action_id == "fixture_retry":
            attempts = state["retry_attempts"].get(action_id, 0) + 1
            state["retry_attempts"][action_id] = attempts
            if attempts < 2:
                return JSONResponse(
                    error("service_unavailable", "Transient upstream failure.", True),
                    503,
                    headers={"Retry-After": "1"},
                )
        previous = state["receipts"].get(idempotency_key)
        if previous is not None:
            return JSONResponse(previous, 201)
        receipt = {
            "receipt_id": f"receipt-{len(state['receipts']) + 1}",
            "status": "committed",
            "action_id": action_id,
            "state_version": 4,
            "event_ids": ["event-fixture-1"],
        }
        state["receipts"][idempotency_key] = receipt
        return JSONResponse(receipt, 201)

    @app.get("/api/v1/games/{game_id}/players/{player_id}/receipts/{receipt_id}")
    async def read_receipt(
        game_id: str, player_id: str, receipt_id: str, request: Request
    ) -> JSONResponse:
        record(request, b"")
        if not auth_ok(request):
            return JSONResponse(error("authentication_required", "Session expired.", True), 401)
        if receipt_id == "fixture-missing-receipt":
            return JSONResponse(error("resource_not_found", "No such receipt.", False), 404)
        return JSONResponse({"receipt_id": receipt_id, "status": "committed"})

    @app.get("/api/v1/games/{game_id}/players/{player_id}/items")
    async def list_items(game_id: str, player_id: str, request: Request) -> JSONResponse:
        record(request, b"")
        if not auth_ok(request):
            return JSONResponse(error("authentication_required", "Session expired.", True), 401)
        cursor = request.query_params.get("cursor", "")
        if cursor == "":
            return JSONResponse(
                {
                    "items": [{"item_id": "fixture_item_a"}, {"item_id": "fixture_item_b"}],
                    "next_cursor": "cursor-2",
                }
            )
        if cursor == "cursor-2":
            return JSONResponse({"items": [{"item_id": "fixture_item_c"}], "next_cursor": None})
        return JSONResponse(error("validation_failed", "Unknown cursor.", False), 422)

    @app.get("/api/v1/games/{game_id}/players/{player_id}/operations/{operation_id}")
    async def read_operation(
        game_id: str, player_id: str, operation_id: str, request: Request
    ) -> JSONResponse:
        record(request, b"")
        if not auth_ok(request):
            return JSONResponse(error("authentication_required", "Session expired.", True), 401)
        polls = state["polls"].get(operation_id, 0) + 1
        state["polls"][operation_id] = polls
        if polls == 1:
            return JSONResponse({"operation_id": operation_id, "status": "queued"})
        if polls == 2:
            return JSONResponse({"operation_id": operation_id, "status": "running"})
        return JSONResponse(
            {"operation_id": operation_id, "status": "succeeded", "result": {"fixture": True}}
        )

    return app


def challenge_parameters(scenario: dict[str, Any]) -> dict[str, int]:
    """Derive the deterministic auth-challenge indexes from the scenario.

    `state_attempt` is the 1-based GET-state attempt that rejects the primary
    credential; `token_call` is the 1-based provider call after which runners
    must serve the refreshed credential.
    """
    state_attempt = 0
    for step in scenario["steps"]:
        if step["operation"] in {"read_state", "read_state_stale_if_match"}:
            state_attempt += 1
        if step["operation"] == "token_refresh_read_state":
            state_attempt += 1
            break
    if state_attempt == 0:
        return {"state_attempt": 10**9, "token_call": 10**9}
    expected = expected_request_log(scenario)
    token_call = 0
    for entry in expected:
        token_call += 1
        if (
            entry["path"].endswith("/state")
            and entry["method"] == "GET"
            and entry["auth_digest"] == _auth_digest(scenario["tokens"]["primary"])
        ):
            state_attempt_seen = sum(
                1
                for prior in expected[:token_call]
                if prior["path"].endswith("/state") and prior["method"] == "GET"
            )
            if state_attempt_seen == state_attempt:
                return {"state_attempt": state_attempt, "token_call": token_call}
    return {"state_attempt": state_attempt, "token_call": 10**9}


def expected_request_log(scenario: dict[str, Any]) -> list[dict[str, str]]:
    """Derive the exact request fingerprint sequence the scenario requires."""
    primary_digest = _auth_digest(scenario["tokens"]["primary"])
    refreshed_digest = _auth_digest(scenario["tokens"]["refreshed"])
    game_id = scenario["game_id"]
    player_id = scenario["player_id"]
    profile_id = scenario["game_profile_id"]
    base = f"/api/v1/games/{game_id}/players/{player_id}"
    requests: list[dict[str, str]] = []
    state_calls = 0
    for step in scenario["steps"]:
        operation = step["operation"]
        if operation == "negotiate_version":
            requests.append(
                _entry("GET", "/api/v1/version", auth=primary_digest, sdk=scenario["sdk_version"])
            )
        elif operation == "read_state":
            state_calls += 1
            requests.append(
                _entry("GET", f"{base}/state", auth=primary_digest, sdk=scenario["sdk_version"])
            )
        elif operation == "read_state_stale_if_match":
            requests.append(
                _entry(
                    "GET",
                    f"{base}/state",
                    auth=primary_digest,
                    sdk=scenario["sdk_version"],
                    if_match='"stale-v1"',
                )
            )
        elif operation == "execute_action":
            requests.extend(_action_entries(step, scenario, auth=primary_digest))
        elif operation == "replay_action":
            requests.extend(_action_entries(step, scenario, auth=primary_digest))
        elif operation == "execute_conflict_action":
            requests.extend(_action_entries(step, scenario, auth=primary_digest))
        elif operation == "execute_retryable_action":
            entry = _action_entries(step, scenario, auth=primary_digest)[0]
            requests.extend([entry, entry])
        elif operation == "paginate_items":
            requests.append(
                _entry(
                    "GET",
                    f"{base}/items",
                    auth=primary_digest,
                    sdk=scenario["sdk_version"],
                    query="",
                )
            )
            requests.append(
                _entry(
                    "GET",
                    f"{base}/items",
                    auth=primary_digest,
                    sdk=scenario["sdk_version"],
                    query="cursor=cursor-2",
                )
            )
        elif operation == "poll_operation":
            path = f"{base}/operations/fixture-operation"
            requests.extend(
                [
                    _entry("GET", path, auth=primary_digest, sdk=scenario["sdk_version"]),
                    _entry("GET", path, auth=primary_digest, sdk=scenario["sdk_version"]),
                    _entry("GET", path, auth=primary_digest, sdk=scenario["sdk_version"]),
                ]
            )
        elif operation == "token_refresh_read_state":
            requests.append(
                _entry("GET", f"{base}/state", auth=primary_digest, sdk=scenario["sdk_version"])
            )
            requests.append(
                _entry("GET", f"{base}/state", auth=refreshed_digest, sdk=scenario["sdk_version"])
            )
        elif operation == "read_missing_receipt":
            requests.append(
                _entry(
                    "GET",
                    f"{base}/receipts/fixture-missing-receipt",
                    auth=refreshed_digest,
                    sdk=scenario["sdk_version"],
                )
            )
        else:
            raise SystemExit(f"unknown scenario operation: {operation}")
    del profile_id, state_calls
    return requests


def _auth_digest(token: str) -> str:
    return hashlib.sha256(f"Bearer {token}".encode()).hexdigest()[:16]


def _body_digest(action_id: str, payload: dict[str, Any], profile_id: str) -> str:
    body = {
        "expected_state_version": 0,
        "game_profile_id": profile_id,
        "payload": payload,
    }
    return hashlib.sha256(canonical_bytes(body)).hexdigest()[:16]


def _action_entries(
    step: dict[str, Any],
    scenario: dict[str, Any],
    *,
    auth: str,
) -> list[dict[str, str]]:
    game_id = scenario["game_id"]
    player_id = scenario["player_id"]
    profile_id = scenario["game_profile_id"]
    action_id = str(step.get("action_id", "fixture_action"))
    path = f"/api/v1/games/{game_id}/players/{player_id}/actions/{action_id}"
    payload = step.get("payload", {})
    key = f"conformance-{scenario['scenario_id']}-{step['step']}"
    entry = _entry(
        "POST",
        path,
        auth=auth,
        sdk=scenario["sdk_version"],
        idempotency=key,
        body=_body_digest(action_id, payload, profile_id),
    )
    return [entry]


def _entry(
    method: str,
    path: str,
    *,
    auth: str,
    sdk: str,
    idempotency: str = "",
    if_match: str = "",
    query: str | None = None,
    body: str = "",
) -> dict[str, str]:
    empty_digest = hashlib.sha256(b"").hexdigest()[:16]
    return {
        "method": method,
        "path": path,
        "query": query if query is not None else "",
        "idempotency_key": idempotency,
        "if_match": if_match,
        "sdk_version": sdk,
        "api_version_header": "1.0.0",
        "auth_digest": auth,
        "body_digest": body if body else empty_digest,
    }


app = create_conformance_app(load_scenario())
