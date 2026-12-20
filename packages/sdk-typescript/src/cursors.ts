/** Opaque cursor handling for collection pagination. */

export class Cursor {
  readonly value: string;

  constructor(value: string) {
    if (!value || value.length > 4096) {
      throw new Error("cursor_invalid");
    }
    this.value = value;
  }
}

export interface Page {
  items: ReadonlyArray<Record<string, unknown>>;
  nextCursor: Cursor | null;
}

export function pageItems(body: unknown): Page {
  if (typeof body !== "object" || body === null || !("items" in body)) {
    throw new Error("page_items_invalid");
  }
  const record = body as Record<string, unknown>;
  if (!Array.isArray(record.items)) {
    throw new Error("page_items_invalid");
  }
  const items = record.items.filter(
    (item): item is Record<string, unknown> => typeof item === "object" && item !== null,
  );
  const rawCursor = record.next_cursor;
  const nextCursor =
    typeof rawCursor === "string" && rawCursor.length > 0 ? new Cursor(rawCursor) : null;
  return { items, nextCursor };
}
