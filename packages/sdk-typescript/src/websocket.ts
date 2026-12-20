/** WebSocket protocol base: typed frame encoding and decoding. */

import { WEBSOCKET_FRAMES } from "./catalog.ts";

export class WebSocketProtocolError extends Error {}

export class WebSocketFrame {
  readonly frame: string;
  readonly body: Record<string, unknown>;

  constructor(frame: string, body: Record<string, unknown>) {
    const definition = WEBSOCKET_FRAMES[frame];
    if (!definition) {
      throw new WebSocketProtocolError("unknown_websocket_frame");
    }
    const declared = new Set<string>(definition.fields);
    const provided = new Set<string>(Object.keys(body));
    if (declared.size !== provided.size || [...declared].some((key) => !provided.has(key))) {
      throw new WebSocketProtocolError("frame_fields_invalid");
    }
    this.frame = frame;
    this.body = body;
  }

  direction(): string {
    return WEBSOCKET_FRAMES[this.frame].direction;
  }

  encode(): string {
    return JSON.stringify({ frame: this.frame, ...this.body });
  }
}

export function encodeFrame(frame: string, body: Record<string, unknown>): string {
  return new WebSocketFrame(frame, body).encode();
}

export function decodeFrame(text: string): WebSocketFrame {
  let payload: unknown;
  try {
    payload = JSON.parse(text);
  } catch {
    throw new WebSocketProtocolError("frame_not_json");
  }
  if (typeof payload !== "object" || payload === null || !("frame" in payload)) {
    throw new WebSocketProtocolError("frame_invalid");
  }
  const record = payload as Record<string, unknown>;
  const frame = typeof record.frame === "string" ? record.frame : "";
  const body = { ...record };
  delete body.frame;
  return new WebSocketFrame(frame, body as Record<string, unknown>);
}
