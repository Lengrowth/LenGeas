package dev.lengeas.sdk

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** An opaque server-issued pagination cursor; never decoded by clients. */
class Cursor(val value: String) {
    init {
        require(value.isNotEmpty() && value.length <= 4096) { "cursor_invalid" }
    }
}

data class Page(val items: List<JsonObject>, val nextCursor: Cursor?)

object Pagination {
    fun readPage(body: JsonElement): Page {
        val record = body as? JsonObject ?: throw IllegalStateException("page_items_invalid")
        val items = (record["items"] as? JsonArray)?.filterIsInstance<JsonObject>() ?: emptyList()
        val rawCursor = (record["next_cursor"] as? JsonPrimitive)?.takeIf { it.isString }?.content
        val next = rawCursor?.takeIf { it.isNotEmpty() }?.let { Cursor(it) }
        return Page(items, next)
    }
}
