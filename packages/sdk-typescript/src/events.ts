/** Typed domain event envelopes. */

import { EVENT_TYPES } from "./catalog.ts";

export interface EventEnvelope {
  eventId: string;
  type: string;
  occurredAt: string;
  gameId: string;
  playerId: string;
  subjectId: string;
  correlationId: string;
  causationId: string;
  payload: Record<string, unknown>;
}

export function parseEvent(body: unknown): EventEnvelope {
  if (typeof body !== "object" || body === null) {
    throw new Error("event_envelope_invalid");
  }
  const record = body as Record<string, unknown>;
  const eventId = typeof record.event_id === "string" ? record.event_id : "";
  const type = typeof record.type === "string" ? record.type : "";
  if (!eventId || !type) {
    throw new Error("event_envelope_invalid");
  }
  return {
    eventId,
    type,
    occurredAt: typeof record.occurred_at === "string" ? record.occurred_at : "",
    gameId: typeof record.game_id === "string" ? record.game_id : "",
    playerId: typeof record.player_id === "string" ? record.player_id : "",
    subjectId: typeof record.subject_id === "string" ? record.subject_id : "",
    correlationId: typeof record.correlation_id === "string" ? record.correlation_id : "",
    causationId: typeof record.causation_id === "string" ? record.causation_id : "",
    payload:
      typeof record.payload === "object" && record.payload !== null
        ? (record.payload as Record<string, unknown>)
        : {},
  };
}

export function isKnownEventType(type: string): boolean {
  return (EVENT_TYPES as readonly string[]).includes(type);
}
