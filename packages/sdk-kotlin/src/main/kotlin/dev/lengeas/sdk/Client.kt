package dev.lengeas.sdk

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration

/** One HTTP round trip; implementations must not retry internally. */
interface Transport {
    fun request(
        method: String,
        url: String,
        headers: Map<String, String>,
        body: String?,
    ): TransportResponse
}

data class TransportResponse(
    val status: Int,
    val headers: Map<String, String>,
    val body: JsonElement,
)

class HttpTransport(baseUrl: String) : Transport {
    private val root = baseUrl.trimEnd('/')
    private val client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build()

    init {
        require(root.startsWith("http://") || root.startsWith("https://")) { "base_url_invalid" }
    }

    override fun request(
        method: String,
        url: String,
        headers: Map<String, String>,
        body: String?,
    ): TransportResponse {
        val builder = HttpRequest.newBuilder().uri(URI.create(root + url))
        for ((key, value) in headers) {
            builder.header(key, value)
        }
        if (body != null) {
            builder.method(method, HttpRequest.BodyPublishers.ofString(body))
        } else {
            builder.method(method, HttpRequest.BodyPublishers.noBody())
        }
        val response = client.send(builder.build(), HttpResponse.BodyHandlers.ofString())
        val lowered = response.headers().map().mapKeys { (key, _) -> key.lowercase() }
            .mapValues { (_, value) -> value.joinToString(",") }
        val parsed = if (response.body().isNotEmpty()) {
            try {
                parseBody(response.body())
            } catch (error: kotlinx.serialization.SerializationException) {
                JsonObject(emptyMap())
            }
        } else {
            JsonObject(emptyMap())
        }
        return TransportResponse(response.statusCode(), lowered, parsed)
    }
}

/** The LenGeas platform REST client. */
class LenGeasClient(
    private val transport: Transport,
    private val tokenProvider: TokenProvider,
    private val sdkVersion: String = "0.1.0",
    private val telemetry: TelemetryHooks = NoTelemetry(),
    private val delayer: (Long) -> Unit = {},
) {
    private var negotiated = false

    private fun requestOnce(
        method: String,
        path: String,
        extraHeaders: Map<String, String> = emptyMap(),
        body: String? = null,
    ): TransportResponse {
        val headers = buildMap {
            put(Catalog.AUTH_HEADER, "${Catalog.AUTH_SCHEME} ${tokenProvider.token()}")
            put(Catalog.SDK_VERSION_HEADER, sdkVersion)
            put(Catalog.VERSION_HEADER, Catalog.API_VERSION)
            putAll(extraHeaders)
        }
        telemetry.onRequest(method, path)
        val started = System.nanoTime()
        val response = transport.request(method, path, headers, body)
        val elapsedMs = ((System.nanoTime() - started) / 1_000_000).toInt()
        telemetry.onResponse(method, path, response.status, elapsedMs)
        return response
    }

    fun request(
        method: String,
        path: String,
        extraHeaders: Map<String, String> = emptyMap(),
        body: String? = null,
    ): TransportResponse {
        ensureNegotiated()
        var attempt = 1
        while (true) {
            val response = requestOnce(method, path, extraHeaders, body)
            if (response.status < 400) {
                return response
            }
            val record = response.body as? JsonObject
            val code = (record?.get("error") as? JsonObject)?.get("code") as? JsonPrimitive
            val codeText = code?.takeIf { it.isString }?.content
            if (response.status == 401 && attempt == 1) {
                attempt++
                continue
            }
            val retryAfterMs = response.headers[Catalog.RETRY_AFTER_HEADER.lowercase()]
                ?.toIntOrNull()?.times(1000)
            val decision = Retry.classify(attempt, response.status, codeText, retryAfterMs?.toLong())
            if (!decision.retryable) {
                val error = ErrorParser.parse(response.body, response.status)
                telemetry.onError(error.code, error.message ?: "")
                throw error
            }
            telemetry.onRetry(decision.attempt, decision.delayMs, decision.reason)
            delayer(decision.delayMs)
            attempt++
        }
    }

    private fun ensureNegotiated() {
        if (negotiated) {
            return
        }
        val response = requestOnce("GET", "${Catalog.BASE_PATH}/version")
        validateServerVersion(response.body, response.status)
        negotiated = true
    }

    private fun validateServerVersion(body: JsonElement, status: Int) {
        val record = body as? JsonObject
        val serverVersion = (record?.get("api_version") as? JsonPrimitive)?.content ?: ""
        val major = serverVersion.split(".").firstOrNull()?.toIntOrNull() ?: -1
        if (status != 200 || major != Catalog.COMPATIBILITY.major) {
            throw ApiError("version_not_supported", "Server major version is not supported.", status, false)
        }
    }

    fun negotiateVersion(): JsonObject {
        if (negotiated) {
            return JsonObject(mapOf("api_version" to JsonPrimitive(Catalog.API_VERSION)))
        }
        val response = requestOnce("GET", "${Catalog.BASE_PATH}/version")
        validateServerVersion(response.body, response.status)
        negotiated = true
        return response.body as JsonObject
    }

    fun readState(gameId: String, playerId: String, ifMatch: String? = null): Pair<JsonObject, String> {
        val path = Catalog.PATHS.getValue("read_state").template
            .replace("{game_id}", gameId)
            .replace("{player_id}", playerId)
        val headers = ifMatch?.let { mapOf(Catalog.IF_MATCH_HEADER to it) } ?: emptyMap()
        val response = request("GET", path, headers)
        val etag = response.headers[Catalog.ETAG_HEADER.lowercase()] ?: ""
        return (response.body as JsonObject to etag)
    }

    fun executeAction(
        gameId: String,
        playerId: String,
        actionId: String,
        payloadJson: String,
        idempotencyKey: String,
        gameProfileId: String,
        expectedStateVersion: Int = 0,
    ): JsonObject {
        require(idempotencyKey.isNotEmpty()) { "idempotency_key_required" }
        val path = Catalog.PATHS.getValue("execute_action").template
            .replace("{game_id}", gameId)
            .replace("{player_id}", playerId)
            .replace("{action_id}", actionId)
        val body = "{\"expected_state_version\":$expectedStateVersion," +
            "\"game_profile_id\":${JsonPrimitive(gameProfileId)}," +
            "\"payload\":$payloadJson}"
        val response = request(
            "POST",
            path,
            mapOf(Catalog.IDEMPOTENCY_HEADER to idempotencyKey),
            body,
        )
        return response.body as JsonObject
    }

    fun readReceipt(gameId: String, playerId: String, receiptId: String): JsonObject {
        val path = Catalog.PATHS.getValue("read_receipt").template
            .replace("{game_id}", gameId)
            .replace("{player_id}", playerId)
            .replace("{receipt_id}", receiptId)
        return request("GET", path).body as JsonObject
    }

    fun pollOperation(
        gameId: String,
        playerId: String,
        operationId: String,
        maxPolls: Int = 10,
    ): JsonObject {
        val path = Catalog.PATHS.getValue("read_operation").template
            .replace("{game_id}", gameId)
            .replace("{player_id}", playerId)
            .replace("{operation_id}", operationId)
        val terminal = Catalog.OPERATION_STATUSES.filterNot { it == "queued" || it == "running" }.toSet()
        repeat(maxPolls) {
            val response = request("GET", path)
            val status = (response.body as? JsonObject)?.get("status") as? JsonPrimitive
            if (response.status == 200 && status?.content in terminal) {
                return response.body as JsonObject
            }
            delayer(1L)
        }
        throw ApiError("operation_polling_timeout", "The operation did not finish.", 504, false)
    }

    fun listAllItems(gameId: String, playerId: String): List<JsonObject> {
        val base = Catalog.PATHS.getValue("list_items").template
            .replace("{game_id}", gameId)
            .replace("{player_id}", playerId)
        val collected = mutableListOf<JsonObject>()
        var cursor: Cursor? = null
        while (true) {
            val path = if (cursor == null) {
                base
            } else {
                "$base?${Catalog.CURSOR_PARAMETER}=${cursor.value}"
            }
            val page = Pagination.readPage(request("GET", path).body)
            collected.addAll(page.items)
            cursor = page.nextCursor
            if (cursor == null) {
                return collected
            }
        }
    }
}
