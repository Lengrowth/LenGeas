"""Generated LenGeas SDK catalog. Do not edit by hand."""

# lengeas-sdk-generator 0.1.0
from dataclasses import dataclass

API_VERSION = "1.0.0"
BASE_PATH = "/api/v1"
AUTH_HEADER = "Authorization"
AUTH_SCHEME = "Bearer"
IDEMPOTENCY_HEADER = "Idempotency-Key"
VERSION_HEADER = "X-LenGeas-Api-Version"
SDK_VERSION_HEADER = "X-LenGeas-Sdk-Version"
REQUEST_ID_HEADER = "X-Request-Id"
RETRY_AFTER_HEADER = "Retry-After"
ETAG_HEADER = "ETag"
IF_MATCH_HEADER = "If-Match"
CURSOR_PARAMETER = "cursor"
PATHS: dict[str, tuple[str, str, bool]] = {
    "read_state": ("GET", "/api/v1/games/{game_id}/players/{player_id}/state", False),
    "execute_action": (
        "POST",
        "/api/v1/games/{game_id}/players/{player_id}/actions/{action_id}",
        True,
    ),
    "read_receipt": (
        "GET",
        "/api/v1/games/{game_id}/players/{player_id}/receipts/{receipt_id}",
        False,
    ),
    "list_progression": ("GET", "/api/v1/games/{game_id}/players/{player_id}/progression", False),
    "list_quests": ("GET", "/api/v1/games/{game_id}/players/{player_id}/quests", False),
    "list_achievements": ("GET", "/api/v1/games/{game_id}/players/{player_id}/achievements", False),
    "list_items": ("GET", "/api/v1/games/{game_id}/players/{player_id}/items", False),
    "read_operation": (
        "GET",
        "/api/v1/games/{game_id}/players/{player_id}/operations/{operation_id}",
        False,
    ),
    "negotiate_version": ("GET", "/api/v1/version", False),
}
ERROR_CODES: dict[str, tuple[int, bool]] = {
    "authentication_required": (401, False),
    "authorization_denied": (403, False),
    "resource_not_found": (404, False),
    "state_conflict": (409, False),
    "idempotency_conflict": (409, False),
    "condition_failed": (409, False),
    "quest_not_completed": (409, False),
    "validation_failed": (422, False),
    "condition_requirements_not_met": (422, False),
    "rate_limited": (429, True),
    "service_unavailable": (503, True),
    "request_timeout": (504, True),
    "unknown_error": (500, False),
}
OPERATION_STATUSES = ["queued", "running", "succeeded", "failed"]
EVENT_TYPES: tuple[str, ...] = (
    "economy.action_committed.v1",
    "progression.node_unlocked.v1",
    "progression.node_completed.v1",
    "quest.started.v1",
    "quest.objective_completed.v1",
    "quest.completed.v1",
    "quest.claimed.v1",
    "achievement.progressed.v1",
    "achievement.unlocked.v1",
)
WEBSOCKET_FRAMES: dict[str, tuple[str, tuple[str, ...]]] = {
    "hello": ("client", ("protocol_version", "token")),
    "welcome": ("server", ("protocol_version", "session_id")),
    "subscribe": ("client", ("topics",)),
    "subscribed": ("server", ("topics",)),
    "event": ("server", ("event",)),
    "error": ("server", ("error",)),
}


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Documented client retry policy."""

    max_attempts: int
    initial_delay_ms: int
    max_delay_ms: int
    backoff_multiplier: int
    retry_on_statuses: tuple[int, ...]
    respect_retry_after: bool


RETRY_POLICY = RetryPolicy(
    5,
    250,
    8000,
    2,
    (
        429,
        503,
        504,
    ),
    True,
)


@dataclass(frozen=True, slots=True)
class Compatibility:
    """SDK-to-API major/minor compatibility contract."""

    major: int
    minor: int
    patch: int
    additive_optional_response_fields: str
    major_mismatch: str


COMPATIBILITY = Compatibility(1, 0, 0, "tolerated", "rejected")
