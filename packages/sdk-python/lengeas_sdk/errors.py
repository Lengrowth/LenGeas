"""Stable error codes with machine-readable retry classification."""

from __future__ import annotations

from typing import Any

from .catalog import ERROR_CODES


class ApiError(RuntimeError):
    """A LenGeas API error envelope with a stable code and retry flag."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int,
        retryable: bool,
        request_id: str = "",
        details: tuple[dict[str, Any], ...] = (),
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retryable = retryable
        self.request_id = request_id
        self.details = tuple(details)


def error_entry(code: str) -> tuple[int, bool] | None:
    """Return the cataloged (http_status, retryable) pair for a code."""
    return ERROR_CODES.get(code)


def parse_error_body(body: dict[str, Any], *, fallback_status: int) -> ApiError:
    """Build an ApiError from the documented error envelope."""
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return ApiError(
            "unknown_error",
            "The server returned an unstructured error.",
            http_status=fallback_status,
            retryable=False,
        )
    code = str(error.get("code", "unknown_error"))
    known = error_entry(code)
    details = error.get("details", [])
    return ApiError(
        code,
        str(error.get("message", "")),
        http_status=known[0] if known else fallback_status,
        retryable=known[1] if known else False,
        request_id=str(error.get("request_id", "")),
        details=tuple(item for item in details if isinstance(item, dict)),
    )
