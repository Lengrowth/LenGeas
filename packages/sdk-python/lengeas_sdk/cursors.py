"""Opaque cursor handling for collection pagination."""

from __future__ import annotations

from typing import Any


class CursorError(ValueError):
    """A cursor was malformed or could not be used opaquely."""


class Cursor:
    """An opaque server-issued pagination cursor.

    Clients treat the value as opaque and echo it back verbatim; they never
    decode, reorder, or synthesize cursor values.
    """

    __slots__ = ("value",)

    def __init__(self, value: str) -> None:
        if not value or len(value) > 4096:
            raise CursorError("cursor_invalid")
        self.value = value

    def as_query(self) -> str:
        return self.value


def page_items(body: dict[str, Any]) -> tuple[list[dict[str, Any]], Cursor | None]:
    """Extract one page of items and the next opaque cursor, if any."""
    items = body.get("items", [])
    if not isinstance(items, list):
        raise CursorError("page_items_invalid")
    next_cursor = body.get("next_cursor")
    cursor = Cursor(str(next_cursor)) if next_cursor else None
    return [item for item in items if isinstance(item, dict)], cursor
