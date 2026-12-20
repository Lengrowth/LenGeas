// Generated LenGeas SDK catalog. Do not edit by hand.
// lengeas-sdk-generator 0.1.0

public enum LenGeasCatalog {
    public static let apiVersion = "1.0.0"
    public static let basePath = "/api/v1"
    public static let authHeader = "Authorization"
    public static let authScheme = "Bearer"
    public static let idempotencyHeader = "Idempotency-Key"
    public static let versionHeader = "X-LenGeas-Api-Version"
    public static let sdkVersionHeader = "X-LenGeas-Sdk-Version"
    public static let requestIdHeader = "X-Request-Id"
    public static let retryAfterHeader = "Retry-After"
    public static let etagHeader = "ETag"
    public static let ifMatchHeader = "If-Match"
    public static let cursorParameter = "cursor"

    public struct PathEntry: Sendable {
        public let method: String
        public let template: String
        public let requiresIdempotency: Bool
    }

    public static let paths: [String: PathEntry] = [
        "read_state": PathEntry(method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/state", requiresIdempotency: false),
        "execute_action": PathEntry(method: "POST", template: "/api/v1/games/{game_id}/players/{player_id}/actions/{action_id}", requiresIdempotency: true),
        "read_receipt": PathEntry(method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/receipts/{receipt_id}", requiresIdempotency: false),
        "list_progression": PathEntry(method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/progression", requiresIdempotency: false),
        "list_quests": PathEntry(method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/quests", requiresIdempotency: false),
        "list_achievements": PathEntry(method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/achievements", requiresIdempotency: false),
        "list_items": PathEntry(method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/items", requiresIdempotency: false),
        "read_operation": PathEntry(method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/operations/{operation_id}", requiresIdempotency: false),
        "negotiate_version": PathEntry(method: "GET", template: "/api/v1/version", requiresIdempotency: false),
    ]

    public struct ErrorEntry: Sendable {
        public let httpStatus: Int
        public let retryable: Bool
    }

    public static let errorCodes: [String: ErrorEntry] = [
        "authentication_required": ErrorEntry(httpStatus: 401, retryable: false),
        "authorization_denied": ErrorEntry(httpStatus: 403, retryable: false),
        "resource_not_found": ErrorEntry(httpStatus: 404, retryable: false),
        "state_conflict": ErrorEntry(httpStatus: 409, retryable: false),
        "idempotency_conflict": ErrorEntry(httpStatus: 409, retryable: false),
        "condition_failed": ErrorEntry(httpStatus: 409, retryable: false),
        "quest_not_completed": ErrorEntry(httpStatus: 409, retryable: false),
        "validation_failed": ErrorEntry(httpStatus: 422, retryable: false),
        "condition_requirements_not_met": ErrorEntry(httpStatus: 422, retryable: false),
        "rate_limited": ErrorEntry(httpStatus: 429, retryable: true),
        "service_unavailable": ErrorEntry(httpStatus: 503, retryable: true),
        "request_timeout": ErrorEntry(httpStatus: 504, retryable: true),
        "unknown_error": ErrorEntry(httpStatus: 500, retryable: false),
    ]

    public static let operationStatuses: [String] = ["queued", "running", "succeeded", "failed"]

    public static let eventTypes: [String] = ["economy.action_committed.v1", "progression.node_unlocked.v1", "progression.node_completed.v1", "quest.started.v1", "quest.objective_completed.v1", "quest.completed.v1", "quest.claimed.v1", "achievement.progressed.v1", "achievement.unlocked.v1"]

    public struct FrameEntry: Sendable {
        public let direction: String
        public let fields: [String]
    }

    public static let webSocketFrames: [String: FrameEntry] = [
        "hello": FrameEntry(direction: "client", fields: ["protocol_version", "token"]),
        "welcome": FrameEntry(direction: "server", fields: ["protocol_version", "session_id"]),
        "subscribe": FrameEntry(direction: "client", fields: ["topics"]),
        "subscribed": FrameEntry(direction: "server", fields: ["topics"]),
        "event": FrameEntry(direction: "server", fields: ["event"]),
        "error": FrameEntry(direction: "server", fields: ["error"]),
    ]

    public struct RetryPolicy: Sendable {
        public let maxAttempts: Int
        public let initialDelayMs: Int
        public let maxDelayMs: Int
        public let backoffMultiplier: Int
        public let retryOnStatuses: [Int]
        public let respectRetryAfter: Bool
    }

    public static let retryPolicy = RetryPolicy(maxAttempts: 5, initialDelayMs: 250, maxDelayMs: 8000, backoffMultiplier: 2, retryOnStatuses: [429, 503, 504], respectRetryAfter: true)

    public struct Compatibility: Sendable {
        public let major: Int
        public let minor: Int
        public let patch: Int
        public let additiveOptionalResponseFields: String
        public let majorMismatch: String
    }

    public static let compatibility = Compatibility(major: 1, minor: 0, patch: 0, additiveOptionalResponseFields: "tolerated", majorMismatch: "rejected")
}
