/** Offline journal primitives for offline-first action queuing. */

export interface JournalEntry {
  journalId: string;
  actionId: string;
  payload: Record<string, unknown>;
  idempotencyKey: string;
  createdAt: string;
  status: "pending" | "committed" | "failed";
}

export class OfflineJournal {
  private readonly entries = new Map<string, JournalEntry>();
  private readonly order: string[] = [];

  append(entry: JournalEntry): void {
    if (!entry.journalId || !entry.actionId) {
      throw new Error("journal_entry_invalid");
    }
    if (this.entries.has(entry.journalId)) {
      throw new Error("journal_entry_duplicate");
    }
    this.entries.set(entry.journalId, entry);
    this.order.push(entry.journalId);
  }

  pending(): ReadonlyArray<JournalEntry> {
    return this.order
      .map((key) => this.entries.get(key))
      .filter((entry): entry is JournalEntry => entry?.status === "pending");
  }

  mark(journalId: string, status: "committed" | "failed"): JournalEntry {
    const entry = this.entries.get(journalId);
    if (!entry) {
      throw new Error("journal_entry_not_found");
    }
    if (entry.status !== "pending") {
      throw new Error("journal_entry_not_pending");
    }
    const updated = { ...entry, status };
    this.entries.set(journalId, updated);
    return updated;
  }

  list(): ReadonlyArray<JournalEntry> {
    return this.order.map((key) => this.entries.get(key) as JournalEntry);
  }

  serialize(): string {
    return JSON.stringify(this.list());
  }

  load(payload: string): void {
    const rows: unknown = JSON.parse(payload);
    if (!Array.isArray(rows)) {
      throw new Error("journal_payload_invalid");
    }
    for (const row of rows) {
      const record = row as JournalEntry;
      this.append({
        journalId: record.journalId,
        actionId: record.actionId,
        payload: record.payload,
        idempotencyKey: record.idempotencyKey,
        createdAt: record.createdAt,
        status: record.status,
      });
    }
  }
}
