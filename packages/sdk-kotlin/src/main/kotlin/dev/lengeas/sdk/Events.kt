package dev.lengeas.sdk

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** One domain fact in past tense with identity and causation metadata. */
data class EventEnvelope(
    val eventId: String,
    val type: String,
    val occurredAt: String,
    val gameId: String,
    val playerId: String,
    val subjectId: String,
    val correlationId: String,
    val causationId: String,
    val payload: JsonObject,
) {
    val knownType: Boolean get() = Catalog.EVENT_TYPES.contains(type)
}

object Events {
    fun parse(body: JsonElement): EventEnvelope {
        val record = body as? JsonObject ?: throw IllegalStateException("event_envelope_invalid")
        val eventId = (record["event_id"] as? JsonPrimitive)?.takeIf { it.isString }?.content
            ?: throw IllegalStateException("event_envelope_invalid")
        val type = (record["type"] as? JsonPrimitive)?.takeIf { it.isString }?.content
            ?: throw IllegalStateException("event_envelope_invalid")
        fun text(name: String) = (record[name] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: ""
        return EventEnvelope(
            eventId,
            type,
            text("occurred_at"),
            text("game_id"),
            text("player_id"),
            text("subject_id"),
            text("correlation_id"),
            text("causation_id"),
            record["payload"] as? JsonObject ?: JsonObject(emptyMap()),
        )
    }
}
