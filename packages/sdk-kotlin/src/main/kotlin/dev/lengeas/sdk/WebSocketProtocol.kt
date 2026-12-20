package dev.lengeas.sdk

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

class WebSocketProtocolError(message: String) : RuntimeException(message)

/** One typed protocol frame; transport wiring stays platform-specific. */
class WebSocketFrame(val frame: String, val body: JsonObject) {
    init {
        val definition = Catalog.WEBSOCKET_FRAMES[frame]
            ?: throw WebSocketProtocolError("unknown_websocket_frame")
        if (definition.fields.toSet() != body.keys) {
            throw WebSocketProtocolError("frame_fields_invalid")
        }
    }

    val direction: String get() = Catalog.WEBSOCKET_FRAMES[frame]!!.direction

    fun encode(): String = Json.encodeToString(
        kotlinx.serialization.json.JsonObject(
            linkedMapOf("frame" to JsonPrimitive(frame)) + body,
        ),
    )
}

object WebSocketProtocol {
    fun encode(frame: String, body: JsonObject): String = WebSocketFrame(frame, body).encode()

    fun decode(text: String): WebSocketFrame {
        val payload = try {
            Json.parseToJsonElement(text)
        } catch (error: kotlinx.serialization.SerializationException) {
            throw WebSocketProtocolError("frame_not_json")
        }
        val record = payload as? JsonObject ?: throw WebSocketProtocolError("frame_invalid")
        val frame = (record["frame"] as? JsonPrimitive)?.takeIf { it.isString }?.content
            ?: throw WebSocketProtocolError("frame_invalid")
        val body = JsonObject(record.entries.filter { it.key != "frame" }.associate { it.key to it.value })
        return WebSocketFrame(frame, body)
    }
}
