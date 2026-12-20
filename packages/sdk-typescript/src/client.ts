/** Typed REST client with retries, idempotency, ETags, cursors, and polling. */

import {
  API_VERSION,
  AUTH_HEADER,
  AUTH_SCHEME,
  BASE_PATH,
  COMPATIBILITY,
  CURSOR_PARAMETER,
  ETAG_HEADER,
  IDEMPOTENCY_HEADER,
  IF_MATCH_HEADER,
  OPERATION_STATUSES,
  PATHS,
  REQUEST_ID_HEADER,
  RETRY_AFTER_HEADER,
  SDK_VERSION_HEADER,
  VERSION_HEADER,
} from "./catalog.ts";
import { pageItems } from "./cursors.ts";
import { ApiError, parseErrorBody } from "./errors.ts";
import { classifyRetry } from "./retry.ts";
import type { TelemetryHooks } from "./telemetry.ts";
import { NoTelemetry } from "./telemetry.ts";
import type { TokenProvider } from "./tokens.ts";

export interface TransportResponse {
  status: number;
  headers: Record<string, string>;
  body: unknown;
}

export interface Transport {
  request(
    method: string,
    url: string,
    headers: Record<string, string>,
    body: string | null,
  ): Promise<TransportResponse>;
}

export class FetchTransport implements Transport {
  private readonly baseUrl: string;

  constructor(baseUrl: string) {
    if (!/^https?:\/\//.test(baseUrl)) {
      throw new Error("base_url_invalid");
    }
    this.baseUrl = baseUrl.replace(/\/$/, "");
  }

  async request(
    method: string,
    url: string,
    headers: Record<string, string>,
    body: string | null,
  ): Promise<TransportResponse> {
    const response = await fetch(`${this.baseUrl}${url}`, {
      method,
      headers,
      body,
    });
    const responseHeaders: Record<string, string> = {};
    response.headers.forEach((value, key) => {
      responseHeaders[key.toLowerCase()] = value;
    });
    let payload: unknown = {};
    try {
      payload = await response.json();
    } catch {
      payload = {};
    }
    return { status: response.status, headers: responseHeaders, body: payload };
  }
}

function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map(canonicalJson).join(",")}]`;
  }
  if (typeof value === "object" && value !== null) {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, item]) => item !== undefined)
      .sort(([left], [right]) => (left < right ? -1 : left > right ? 1 : 0));
    return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${canonicalJson(item)}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

export class LenGeasClient {
  private negotiated = false;
  private readonly telemetry: TelemetryHooks;
  private readonly delayer: (delayMs: number) => Promise<void>;
  private readonly transport: Transport;
  private readonly tokenProvider: TokenProvider;
  private readonly sdkVersion: string;

  constructor(
    transport: Transport,
    tokenProvider: TokenProvider,
    options: {
      sdkVersion?: string;
      telemetry?: TelemetryHooks;
      delayer?: (delayMs: number) => Promise<void>;
    } = {},
  ) {
    this.transport = transport;
    this.tokenProvider = tokenProvider;
    this.sdkVersion = options.sdkVersion ?? "0.1.0";
    this.telemetry = options.telemetry ?? new NoTelemetry();
    this.delayer = options.delayer ?? ((delayMs: number) => new Promise((resolve) => {
      setTimeout(resolve, delayMs);
    }));
  }

  private async requestOnce(
    method: string,
    path: string,
    headers: Record<string, string> = {},
    body?: Record<string, unknown>,
  ): Promise<TransportResponse> {
    const requestHeaders: Record<string, string> = {
      [AUTH_HEADER]: `${AUTH_SCHEME} ${await this.tokenProvider.token()}`,
      [SDK_VERSION_HEADER]: this.sdkVersion,
      [VERSION_HEADER]: API_VERSION,
      ...headers,
    };
    const encoded = body === undefined ? null : canonicalJson(body);
    this.telemetry.onRequest(method, path);
    const started = Date.now();
    const response = await this.transport.request(method, path, requestHeaders, encoded);
    this.telemetry.onResponse(method, path, response.status, Date.now() - started);
    return response;
  }

  private async request(
    method: string,
    path: string,
    headers: Record<string, string> = {},
    body?: Record<string, unknown>,
  ): Promise<TransportResponse> {
    await this.ensureNegotiated();
    let attempt = 1;
    for (;;) {
      const response = await this.requestOnce(method, path, headers, body);
      if (response.status < 400) {
        return response;
      }
      const record =
        typeof response.body === "object" && response.body !== null && "error" in response.body
          ? ((response.body as { error: unknown }).error as Record<string, unknown>)
          : {};
      const code = typeof record.code === "string" ? record.code : "";
      if (response.status === 401 && attempt === 1) {
        attempt += 1;
        continue;
      }
      const retryAfter = response.headers[RETRY_AFTER_HEADER.toLowerCase()];
      const retryAfterMs = retryAfter && /^\d+$/.test(retryAfter) ? Number(retryAfter) * 1000 : null;
      const decision = classifyRetry({
        attempt,
        httpStatus: response.status,
        code,
        retryAfterMs,
      });
      if (!decision.retryable) {
        const error = parseErrorBody(response.body, response.status);
        this.telemetry.onError(error.code, error.message);
        throw error;
      }
      this.telemetry.onRetry(decision.attempt, decision.delayMs, decision.reason);
      await this.delayer(decision.delayMs);
      attempt += 1;
    }
  }

  private async ensureNegotiated(): Promise<void> {
    if (this.negotiated) {
      return;
    }
    const response = await this.requestOnce("GET", `${BASE_PATH}/version`);
    const record = typeof response.body === "object" && response.body !== null
      ? (response.body as Record<string, unknown>)
      : {};
    this.validateServerVersion(record, response.status);
    this.negotiated = true;
  }

  private validateServerVersion(record: Record<string, unknown>, status: number): void {
    const serverVersion = typeof record.api_version === "string" ? record.api_version : "";
    const major = Number(serverVersion.split(".")[0] ?? "-1");
    if (status !== 200 || major !== COMPATIBILITY.major) {
      throw new ApiError("version_not_supported", "Server major version is not supported.", {
        httpStatus: status,
        retryable: false,
      });
    }
  }

  async negotiateVersion(): Promise<Record<string, unknown>> {
    if (this.negotiated) {
      return { api_version: API_VERSION };
    }
    const response = await this.requestOnce("GET", `${BASE_PATH}/version`);
    const record = (response.body ?? {}) as Record<string, unknown>;
    this.validateServerVersion(record, response.status);
    this.negotiated = true;
    return record;
  }

  async readState(
    gameId: string,
    playerId: string,
    options: { ifMatch?: string } = {},
  ): Promise<{ body: Record<string, unknown>; etag: string }> {
    const path = PATHS.read_state.template
      .replace("{game_id}", gameId)
      .replace("{player_id}", playerId);
    const headers: Record<string, string> = {};
    if (options.ifMatch) {
      headers[IF_MATCH_HEADER] = options.ifMatch;
    }
    const response = await this.request("GET", path, headers);
    return {
      body: (response.body ?? {}) as Record<string, unknown>,
      etag: response.headers[ETAG_HEADER.toLowerCase()] ?? "",
    };
  }

  async executeAction(
    gameId: string,
    playerId: string,
    actionId: string,
    payload: Record<string, unknown>,
    options: { idempotencyKey: string; expectedStateVersion?: number; gameProfileId?: string },
  ): Promise<Record<string, unknown>> {
    if (!options.idempotencyKey) {
      throw new Error("idempotency_key_required");
    }
    const path = PATHS.execute_action.template
      .replace("{game_id}", gameId)
      .replace("{player_id}", playerId)
      .replace("{action_id}", actionId);
    const response = await this.request(
      "POST",
      path,
      { [IDEMPOTENCY_HEADER]: options.idempotencyKey },
      {
        payload,
        expected_state_version: options.expectedStateVersion ?? 0,
        game_profile_id: options.gameProfileId ?? "",
      },
    );
    return (response.body ?? {}) as Record<string, unknown>;
  }

  async readReceipt(
    gameId: string,
    playerId: string,
    receiptId: string,
  ): Promise<Record<string, unknown>> {
    const path = PATHS.read_receipt.template
      .replace("{game_id}", gameId)
      .replace("{player_id}", playerId)
      .replace("{receipt_id}", receiptId);
    const response = await this.request("GET", path);
    return (response.body ?? {}) as Record<string, unknown>;
  }

  async listProgression(gameId: string, playerId: string, graphId: string): Promise<Record<string, unknown>> {
    const path = `${PATHS.list_progression.template
      .replace("{game_id}", gameId)
      .replace("{player_id}", playerId)}?graph_id=${encodeURIComponent(graphId)}`;
    const response = await this.request("GET", path);
    return (response.body ?? {}) as Record<string, unknown>;
  }

  async listQuests(gameId: string, playerId: string): Promise<Record<string, unknown>> {
    const path = `${PATHS.list_quests.template
      .replace("{game_id}", gameId)
      .replace("{player_id}", playerId)}?game_profile_id=profile`;
    const response = await this.request("GET", path);
    return (response.body ?? {}) as Record<string, unknown>;
  }

  async listAchievements(gameId: string, playerId: string): Promise<Record<string, unknown>> {
    const path = `${PATHS.list_achievements.template
      .replace("{game_id}", gameId)
      .replace("{player_id}", playerId)}?game_profile_id=profile`;
    const response = await this.request("GET", path);
    return (response.body ?? {}) as Record<string, unknown>;
  }

  async pollOperation(
    gameId: string,
    playerId: string,
    operationId: string,
    options: { maxPolls?: number } = {},
  ): Promise<Record<string, unknown>> {
    const path = PATHS.read_operation.template
      .replace("{game_id}", gameId)
      .replace("{player_id}", playerId)
      .replace("{operation_id}", operationId);
    const terminal: readonly string[] = OPERATION_STATUSES.filter(
      (status) => status !== "queued" && status !== "running",
    );
    for (let index = 0; index < (options.maxPolls ?? 10); index += 1) {
      const response = await this.request("GET", path);
      const record = (response.body ?? {}) as Record<string, unknown>;
      if (response.status === 200 && typeof record.status === "string" && terminal.includes(record.status)) {
        return record;
      }
      await this.delayer(1);
    }
    throw new ApiError("operation_polling_timeout", "The operation did not finish.", {
      httpStatus: 504,
      retryable: false,
    });
  }

  async listAllItems(gameId: string, playerId: string): Promise<Array<Record<string, unknown>>> {
    const base = PATHS.list_items.template
      .replace("{game_id}", gameId)
      .replace("{player_id}", playerId);
    const collected: Array<Record<string, unknown>> = [];
    let cursor: string | null = null;
    for (;;) {
      const path = cursor ? `${base}?${CURSOR_PARAMETER}=${encodeURIComponent(cursor)}` : base;
      const response = await this.request("GET", path);
      const page = pageItems(response.body);
      collected.push(...page.items);
      cursor = page.nextCursor?.value ?? null;
      if (!cursor) {
        return collected;
      }
    }
  }
}

export const REQUEST_ID_HEADER_NAME = REQUEST_ID_HEADER;
export const SDK_CATALOG_VERSION = API_VERSION;
