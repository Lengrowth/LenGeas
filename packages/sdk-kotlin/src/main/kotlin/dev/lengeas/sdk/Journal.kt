package dev.lengeas.sdk

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** One queued client action waiting for durable server execution. */
data class JournalEntry(
    val journalId: String,
    val actionId: String,
    val payloadJson: String,
    val idempotencyKey: String,
    val createdAt: String,
    val status: String,
) {
    init {
        require(journalId.isNotEmpty() && actionId.isNotEmpty()) { "journal_entry_invalid" }
        require(status in setOf("pending", "committed", "failed")) { "journal_status_invalid" }
    }

    companion object {
        fun create(journalId: String, actionId: String, payloadJson: String) = JournalEntry(
            journalId,
            actionId,
            payloadJson,
            "journal:$journalId",
            java.time.Instant.now().toString(),
            "pending",
        )
    }
}

/** Append-only local journal; committed entries are never rewritten. */
class OfflineJournal {
    private val entries = LinkedHashMap<String, JournalEntry>()

    fun append(entry: JournalEntry) {
        require(!entries.containsKey(entry.journalId)) { "journal_entry_duplicate" }
        entries[entry.journalId] = entry
    }

    fun pending(): List<JournalEntry> = entries.values.filter { it.status == "pending" }

    fun mark(journalId: String, status: String): JournalEntry {
        val entry = entries[journalId] ?: throw IllegalStateException("journal_entry_not_found")
        require(entry.status == "pending") { "journal_entry_not_pending" }
        val updated = entry.copy(status = status)
        entries[journalId] = updated
        return updated
    }

    fun list(): List<JournalEntry> = entries.values.toList()

    fun serialize(): String = JsonArray(list().map { entry ->
        JsonObject(
            linkedMapOf(
                "journalId" to JsonPrimitive(entry.journalId),
                "actionId" to JsonPrimitive(entry.actionId),
                "payloadJson" to JsonPrimitive(entry.payloadJson),
                "idempotencyKey" to JsonPrimitive(entry.idempotencyKey),
                "createdAt" to JsonPrimitive(entry.createdAt),
                "status" to JsonPrimitive(entry.status),
            ),
        )
    }).toString()

    fun load(payload: String) {
        val array = Json.parseToJsonElement(payload) as? JsonArray
            ?: throw IllegalStateException("journal_payload_invalid")
        for (item in array) {
            val record = item as? JsonObject ?: throw IllegalStateException("journal_payload_invalid")
            append(
                JournalEntry(
                    (record["journalId"] as JsonPrimitive).content,
                    (record["actionId"] as JsonPrimitive).content,
                    (record["payloadJson"] as JsonPrimitive).content,
                    (record["idempotencyKey"] as JsonPrimitive).content,
                    (record["createdAt"] as JsonPrimitive).content,
                    (record["status"] as JsonPrimitive).content,
                ),
            )
        }
    }
}
