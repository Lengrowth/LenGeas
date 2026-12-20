/** Retry classification from the generated catalog policy. */

import { ERROR_CODES, RETRY_POLICY } from "./catalog.ts";

export interface RetryDecision {
  retryable: boolean;
  delayMs: number;
  attempt: number;
  reason: string;
}

export function classifyRetry(input: {
  attempt: number;
  httpStatus: number;
  code?: string;
  retryAfterMs?: number | null;
}): RetryDecision {
  const entry = input.code ? ERROR_CODES[input.code] : undefined;
  const codeRetryable = entry?.retryable ?? false;
  const statusRetryable = RETRY_POLICY.retryOnStatuses.includes(input.httpStatus);
  if ((!codeRetryable && !statusRetryable) || input.attempt >= RETRY_POLICY.maxAttempts) {
    return { retryable: false, delayMs: 0, attempt: input.attempt, reason: "not_retryable" };
  }
  let delay = Math.min(
    RETRY_POLICY.initialDelayMs * RETRY_POLICY.backoffMultiplier ** (input.attempt - 1),
    RETRY_POLICY.maxDelayMs,
  );
  if (input.retryAfterMs != null && RETRY_POLICY.respectRetryAfter) {
    delay = Math.max(delay, Math.min(input.retryAfterMs, RETRY_POLICY.maxDelayMs));
  }
  return { retryable: true, delayMs: Math.floor(delay), attempt: input.attempt, reason: "retryable" };
}
