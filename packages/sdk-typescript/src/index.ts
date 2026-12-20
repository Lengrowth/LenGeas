/** LenGeas TypeScript SDK public surface. */

export type HealthResponse = {
  service: string;
  version: string;
  status: "ok";
};

export {
  API_VERSION,
  AUTH_HEADER,
  AUTH_SCHEME,
  BASE_PATH,
  COMPATIBILITY,
  CURSOR_PARAMETER,
  ERROR_CODES,
  ETAG_HEADER,
  EVENT_TYPES,
  IDEMPOTENCY_HEADER,
  IF_MATCH_HEADER,
  OPERATION_STATUSES,
  PATHS,
  REQUEST_ID_HEADER,
  RETRY_POLICY,
  RETRY_AFTER_HEADER,
  SDK_VERSION_HEADER,
  VERSION_HEADER,
  WEBSOCKET_FRAMES,
} from "./catalog.ts";
export { ApiError, parseErrorBody } from "./errors.ts";
export { classifyRetry } from "./retry.ts";
export type { RetryDecision } from "./retry.ts";
export { Cursor, pageItems } from "./cursors.ts";
export type { Page } from "./cursors.ts";
export { OfflineJournal } from "./journal.ts";
export type { JournalEntry } from "./journal.ts";
export { isKnownEventType, parseEvent } from "./events.ts";
export type { EventEnvelope } from "./events.ts";
export { decodeFrame, encodeFrame, WebSocketFrame, WebSocketProtocolError } from "./websocket.ts";
export { InMemoryTelemetry, NoTelemetry } from "./telemetry.ts";
export type { TelemetryHooks } from "./telemetry.ts";
export { StaticTokenProvider } from "./tokens.ts";
export type { TokenProvider } from "./tokens.ts";
export { FetchTransport, LenGeasClient } from "./client.ts";
export type { Transport, TransportResponse } from "./client.ts";
export { commandFingerprint, newIdempotencyKey } from "./idempotency.ts";
