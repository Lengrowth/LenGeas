/** Generated LenGeas SDK catalog. Do not edit by hand. */
// lengeas-sdk-generator 0.1.0
export const API_VERSION = "1.0.0";
export const BASE_PATH = "/api/v1";
export const AUTH_HEADER = "Authorization";
export const AUTH_SCHEME = "Bearer";
export const IDEMPOTENCY_HEADER = "Idempotency-Key";
export const VERSION_HEADER = "X-LenGeas-Api-Version";
export const SDK_VERSION_HEADER = "X-LenGeas-Sdk-Version";
export const REQUEST_ID_HEADER = "X-Request-Id";
export const RETRY_AFTER_HEADER = "Retry-After";
export const ETAG_HEADER = "ETag";
export const IF_MATCH_HEADER = "If-Match";
export const CURSOR_PARAMETER = "cursor";
export interface PathEntry {
  method: string;
  template: string;
  requiresIdempotency: boolean;
}
export const PATHS: Record<string, PathEntry> = {
  "read_state": { method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/state", requiresIdempotency: false },
  "execute_action": { method: "POST", template: "/api/v1/games/{game_id}/players/{player_id}/actions/{action_id}", requiresIdempotency: true },
  "read_receipt": { method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/receipts/{receipt_id}", requiresIdempotency: false },
  "list_progression": { method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/progression", requiresIdempotency: false },
  "list_quests": { method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/quests", requiresIdempotency: false },
  "list_achievements": { method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/achievements", requiresIdempotency: false },
  "list_items": { method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/items", requiresIdempotency: false },
  "read_operation": { method: "GET", template: "/api/v1/games/{game_id}/players/{player_id}/operations/{operation_id}", requiresIdempotency: false },
  "negotiate_version": { method: "GET", template: "/api/v1/version", requiresIdempotency: false },
};
export interface ErrorEntry { httpStatus: number; retryable: boolean; }
export const ERROR_CODES: Record<string, ErrorEntry> = {
  "authentication_required": { httpStatus: 401, retryable: false },
  "authorization_denied": { httpStatus: 403, retryable: false },
  "resource_not_found": { httpStatus: 404, retryable: false },
  "state_conflict": { httpStatus: 409, retryable: false },
  "idempotency_conflict": { httpStatus: 409, retryable: false },
  "condition_failed": { httpStatus: 409, retryable: false },
  "quest_not_completed": { httpStatus: 409, retryable: false },
  "validation_failed": { httpStatus: 422, retryable: false },
  "condition_requirements_not_met": { httpStatus: 422, retryable: false },
  "rate_limited": { httpStatus: 429, retryable: true },
  "service_unavailable": { httpStatus: 503, retryable: true },
  "request_timeout": { httpStatus: 504, retryable: true },
  "unknown_error": { httpStatus: 500, retryable: false },
};
export const OPERATION_STATUSES = ["queued", "running", "succeeded", "failed"] as const;
export const EVENT_TYPES = ["economy.action_committed.v1", "progression.node_unlocked.v1", "progression.node_completed.v1", "quest.started.v1", "quest.objective_completed.v1", "quest.completed.v1", "quest.claimed.v1", "achievement.progressed.v1", "achievement.unlocked.v1"] as const;
export interface FrameEntry { direction: string; fields: string[]; }
export const WEBSOCKET_FRAMES: Record<string, FrameEntry> = {
  "hello": { direction: "client", fields: ["protocol_version", "token"] },
  "welcome": { direction: "server", fields: ["protocol_version", "session_id"] },
  "subscribe": { direction: "client", fields: ["topics"] },
  "subscribed": { direction: "server", fields: ["topics"] },
  "event": { direction: "server", fields: ["event"] },
  "error": { direction: "server", fields: ["error"] },
};
export interface RetryPolicy {
  maxAttempts: number;
  initialDelayMs: number;
  maxDelayMs: number;
  backoffMultiplier: number;
  retryOnStatuses: number[];
  respectRetryAfter: boolean;
}
export const RETRY_POLICY: RetryPolicy = {
  maxAttempts: 5,
  initialDelayMs: 250,
  maxDelayMs: 8000,
  backoffMultiplier: 2,
  retryOnStatuses: [429, 503, 504],
  respectRetryAfter: true,
};
export interface Compatibility {
  major: number;
  minor: number;
  patch: number;
  additiveOptionalResponseFields: string;
  majorMismatch: string;
}
export const COMPATIBILITY: Compatibility = {
  major: 1,
  minor: 0,
  patch: 0,
  additiveOptionalResponseFields: "tolerated",
  majorMismatch: "rejected",
};
