import Foundation

/// One queued client action waiting for durable server execution.
public struct JournalEntry: Codable, Sendable {
    public let journalId: String
    public let actionId: String
    public let payloadJson: String
    public let idempotencyKey: String
    public let createdAt: String
    public let status: String

    public init(
        journalId: String,
        actionId: String,
        payloadJson: String,
        idempotencyKey: String? = nil,
        createdAt: String? = nil,
        status: String = "pending"
    ) {
        precondition(!journalId.isEmpty && !actionId.isEmpty, "journal_entry_invalid")
        self.journalId = journalId
        self.actionId = actionId
        self.payloadJson = payloadJson
        self.idempotencyKey = idempotencyKey ?? "journal:\(journalId)"
        self.createdAt = createdAt ?? ISO8601DateFormatter().string(from: Date())
        self.status = status
    }
}

/// Append-only local journal; committed entries are never rewritten.
public final class OfflineJournal: @unchecked Sendable {
    private var entries: [String: JournalEntry] = [:]
    private var order: [String] = []
    private let lock = NSLock()

    public init() {}

    public func append(_ entry: JournalEntry) {
        lock.lock()
        defer { lock.unlock() }
        precondition(!entries.keys.contains(entry.journalId), "journal_entry_duplicate")
        entries[entry.journalId] = entry
        order.append(entry.journalId)
    }

    public func pending() -> [JournalEntry] {
        lock.lock()
        defer { lock.unlock() }
        return order.compactMap { entries[$0] }.filter { $0.status == "pending" }
    }

    public func mark(journalId: String, status: String) -> JournalEntry {
        lock.lock()
        defer { lock.unlock() }
        guard let entry = entries[journalId] else {
            fatalError("journal_entry_not_found")
        }
        precondition(entry.status == "pending", "journal_entry_not_pending")
        let updated = JournalEntry(
            journalId: entry.journalId,
            actionId: entry.actionId,
            payloadJson: entry.payloadJson,
            idempotencyKey: entry.idempotencyKey,
            createdAt: entry.createdAt,
            status: status
        )
        entries[journalId] = updated
        return updated
    }

    public func list() -> [JournalEntry] {
        lock.lock()
        defer { lock.unlock() }
        return order.compactMap { entries[$0] }
    }

    public func serialize() -> String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return String(data: try! encoder.encode(list()), encoding: .utf8) ?? "[]"
    }

    public func load(payload: String) {
        let decoder = JSONDecoder()
        let rows = try! decoder.decode([JournalEntry].self, from: Data(payload.utf8))
        for row in rows {
            append(row)
        }
    }
}
