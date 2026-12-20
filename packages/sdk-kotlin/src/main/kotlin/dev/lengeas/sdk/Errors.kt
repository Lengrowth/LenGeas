package dev.lengeas.sdk

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject

/** A LenGeas API error envelope with a stable code and retry flag. */
class ApiError(
    val code: String,
    message: String,
    val httpStatus: Int,
    val retryable: Boolean,
    val requestId: String = "",
) : RuntimeException("$code: $message")

private val bodyJson = Json { ignoreUnknownKeys = true }

fun parseBody(text: String): JsonElement = bodyJson.parseToJsonElement(text).jsonObject

object ErrorParser {
    fun parse(body: JsonElement, fallbackStatus: Int): ApiError {
        val envelope = (body as? JsonObject)?.get("error") as? JsonObject
            ?: return ApiError("unknown_error", "The server returned an unstructured error.", fallbackStatus, false)
        val code = (envelope["code"] as? JsonPrimitive)?.content ?: "unknown_error"
        val message = (envelope["message"] as? JsonPrimitive)?.content ?: ""
        val requestId = (envelope["request_id"] as? JsonPrimitive)?.content ?: ""
        val known = Catalog.ERROR_CODES[code]
        return ApiError(code, message, known?.httpStatus ?: fallbackStatus, known?.retryable ?: false, requestId)
    }
}
