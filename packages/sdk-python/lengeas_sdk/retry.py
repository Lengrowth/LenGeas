"""Retry classification from the generated catalog policy."""

from __future__ import annotations

from dataclasses import dataclass

from .catalog import ERROR_CODES, RETRY_POLICY


@dataclass(frozen=True, slots=True)
class RetryDecision:
    """Whether a failed attempt may be retried and how long to wait."""

    retryable: bool
    delay_ms: int
    attempt: int
    reason: str


def classify_retry(
    *,
    attempt: int,
    http_status: int,
    code: str = "",
    retry_after_ms: int | None = None,
) -> RetryDecision:
    """Classify one failed attempt against the documented retry policy."""
    entry = ERROR_CODES.get(code)
    code_retryable = entry[1] if entry is not None else False
    status_retryable = http_status in set(RETRY_POLICY.retry_on_statuses)
    retryable = code_retryable or status_retryable
    if not retryable or attempt >= RETRY_POLICY.max_attempts:
        return RetryDecision(False, 0, attempt, "not_retryable")
    delay = min(
        RETRY_POLICY.initial_delay_ms * (RETRY_POLICY.backoff_multiplier ** (attempt - 1)),
        RETRY_POLICY.max_delay_ms,
    )
    if retry_after_ms is not None and RETRY_POLICY.respect_retry_after:
        delay = max(delay, min(retry_after_ms, RETRY_POLICY.max_delay_ms))
    return RetryDecision(True, int(delay), attempt, "retryable")


def retry_delay_ms(decision: RetryDecision) -> int:
    """Return the delay a caller should honor before the next attempt."""
    return decision.delay_ms
