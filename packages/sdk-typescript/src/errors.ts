/** Stable error codes with machine-readable retry classification. */

import { ERROR_CODES } from "./catalog.ts";

export class ApiError extends Error {
  readonly code: string;
  readonly httpStatus: number;
  readonly retryable: boolean;
  readonly requestId: string;
  readonly details: ReadonlyArray<Record<string, unknown>>;

  constructor(
    code: string,
    message: string,
    options: {
      httpStatus: number;
      retryable: boolean;
      requestId?: string;
      details?: ReadonlyArray<Record<string, unknown>>;
    },
  ) {
    super(`${code}: ${message}`);
    this.code = code;
    this.httpStatus = options.httpStatus;
    this.retryable = options.retryable;
    this.requestId = options.requestId ?? "";
    this.details = options.details ?? [];
  }
}

export function parseErrorBody(
  body: unknown,
  fallbackStatus: number,
): ApiError {
  if (typeof body !== "object" || body === null || !("error" in body)) {
    return new ApiError("unknown_error", "The server returned an unstructured error.", {
      httpStatus: fallbackStatus,
      retryable: false,
    });
  }
  const envelope = (body as { error: unknown }).error;
  if (typeof envelope !== "object" || envelope === null) {
    return new ApiError("unknown_error", "The server returned an unstructured error.", {
      httpStatus: fallbackStatus,
      retryable: false,
    });
  }
  const record = envelope as Record<string, unknown>;
  const code = typeof record.code === "string" ? record.code : "unknown_error";
  const catalogEntry = ERROR_CODES[code];
  return new ApiError(code, typeof record.message === "string" ? record.message : "", {
    httpStatus: catalogEntry?.httpStatus ?? fallbackStatus,
    retryable: catalogEntry?.retryable ?? false,
    requestId: typeof record.request_id === "string" ? record.request_id : "",
    details: Array.isArray(record.details)
      ? (record.details as unknown[]).filter(
          (item): item is Record<string, unknown> =>
            typeof item === "object" && item !== null,
        )
      : [],
  });
}
