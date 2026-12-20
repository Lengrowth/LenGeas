// Generated LenGeas SDK catalog. Do not edit by hand.
// lengeas-sdk-generator 0.1.0
package dev.lengeas.sdk

object Catalog {
    const val API_VERSION = "1.0.0"
    const val BASE_PATH = "/api/v1"
    const val AUTH_HEADER = "Authorization"
    const val AUTH_SCHEME = "Bearer"
    const val IDEMPOTENCY_HEADER = "Idempotency-Key"
    const val VERSION_HEADER = "X-LenGeas-Api-Version"
    const val SDK_VERSION_HEADER = "X-LenGeas-Sdk-Version"
    const val REQUEST_ID_HEADER = "X-Request-Id"
    const val RETRY_AFTER_HEADER = "Retry-After"
    const val ETAG_HEADER = "ETag"
    const val IF_MATCH_HEADER = "If-Match"
    const val CURSOR_PARAMETER = "cursor"

    data class PathEntry(val method: String, val template: String, val requiresIdempotency: Boolean)

    val PATHS: Map<String, PathEntry> = mapOf(
        "read_state" to PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/state", false),
        "execute_action" to PathEntry("POST", "/api/v1/games/{game_id}/players/{player_id}/actions/{action_id}", true),
        "read_receipt" to PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/receipts/{receipt_id}", false),
        "list_progression" to PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/progression", false),
        "list_quests" to PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/quests", false),
        "list_achievements" to PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/achievements", false),
        "list_items" to PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/items", false),
        "read_operation" to PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/operations/{operation_id}", false),
        "negotiate_version" to PathEntry("GET", "/api/v1/version", false),
    )

    data class ErrorEntry(val httpStatus: Int, val retryable: Boolean)

    val ERROR_CODES: Map<String, ErrorEntry> = mapOf(
        "authentication_required" to ErrorEntry(401, false),
        "authorization_denied" to ErrorEntry(403, false),
        "resource_not_found" to ErrorEntry(404, false),
        "state_conflict" to ErrorEntry(409, false),
        "idempotency_conflict" to ErrorEntry(409, false),
        "condition_failed" to ErrorEntry(409, false),
        "quest_not_completed" to ErrorEntry(409, false),
        "validation_failed" to ErrorEntry(422, false),
        "condition_requirements_not_met" to ErrorEntry(422, false),
        "rate_limited" to ErrorEntry(429, true),
        "service_unavailable" to ErrorEntry(503, true),
        "request_timeout" to ErrorEntry(504, true),
        "unknown_error" to ErrorEntry(500, false),
    )

    val OPERATION_STATUSES: List<String> = listOf("queued", "running", "succeeded", "failed")

    val EVENT_TYPES: List<String> = listOf("economy.action_committed.v1", "progression.node_unlocked.v1", "progression.node_completed.v1", "quest.started.v1", "quest.objective_completed.v1", "quest.completed.v1", "quest.claimed.v1", "achievement.progressed.v1", "achievement.unlocked.v1")

    data class FrameEntry(val direction: String, val fields: List<String>)

    val WEBSOCKET_FRAMES: Map<String, FrameEntry> = mapOf(
        "hello" to FrameEntry("client", listOf("protocol_version", "token")),
        "welcome" to FrameEntry("server", listOf("protocol_version", "session_id")),
        "subscribe" to FrameEntry("client", listOf("topics")),
        "subscribed" to FrameEntry("server", listOf("topics")),
        "event" to FrameEntry("server", listOf("event")),
        "error" to FrameEntry("server", listOf("error")),
    )

    data class RetryPolicy(
        val maxAttempts: Int,
        val initialDelayMs: Long,
        val maxDelayMs: Long,
        val backoffMultiplier: Long,
        val retryOnStatuses: List<Int>,
        val respectRetryAfter: Boolean,
    )

    val RETRY_POLICY = RetryPolicy(5, 250, 8000, 2, listOf(429, 503, 504), True)

    data class Compatibility(
        val major: Int,
        val minor: Int,
        val patch: Int,
        val additiveOptionalResponseFields: String,
        val majorMismatch: String,
    )

    val COMPATIBILITY = Compatibility(1, 0, 0, "tolerated", "rejected")
}
