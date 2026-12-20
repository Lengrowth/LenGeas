package dev.lengeas.sdk.conformance

import dev.lengeas.sdk.ApiError
import dev.lengeas.sdk.HttpTransport
import dev.lengeas.sdk.LenGeasClient
import dev.lengeas.sdk.TokenProvider
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse

/** Runs the neutral conformance scenario through the Kotlin SDK. */
private class ScriptedTokenProvider(
    private val primary: String,
    private val refreshed: String,
    private val switchAfter: Int,
) : TokenProvider {
    private var calls = 0

    override fun token(): String {
        calls++
        return if (calls <= switchAfter) primary else refreshed
    }
}

private fun canonicalize(element: kotlinx.serialization.json.JsonElement): String {
    val sorted = canonicalElement(element)
    return Json.encodeToString(kotlinx.serialization.json.JsonObject.serializer(), sorted as JsonObject)
}

private fun canonicalElement(element: kotlinx.serialization.json.JsonElement): kotlinx.serialization.json.JsonElement {
    return when (element) {
        is JsonObject -> JsonObject(
            element.entries
                .sortedBy { (key, _) -> key }
                .associate { (key, value) -> key to canonicalElement(value) },
        )
        is JsonArray -> JsonArray(element.map { canonicalElement(it) })
        else -> element
    }
}

fun main(args: Array<String>) {
    val baseUrl = args.firstOrNull()
        ?: System.getenv("CONFORMANCE_BASE_URL")
        ?: "http://127.0.0.1:8788"
    val root = findRoot()
    val scenario = Json.parseToJsonElement(
        java.nio.file.Files.readString(java.nio.file.Path.of(root, "tests", "contract", "sdk-conformance", "scenarios.json")),
    ) as JsonObject
    val scenarioId = scenario["scenario_id"]!!.jsonContent()
    val gameId = scenario["game_id"]!!.jsonContent()
    val playerId = scenario["player_id"]!!.jsonContent()
    val profileId = scenario["game_profile_id"]!!.jsonContent()
    val tokens = scenario["tokens"] as JsonObject
    val sdkVersion = scenario["sdk_version"]!!.jsonContent()

    val direct = HttpClient.newHttpClient()
    val reportBefore = Json.parseToJsonElement(
        direct.send(
            HttpRequest.newBuilder(URI.create("$baseUrl/__conformance/report")).GET().build(),
            HttpResponse.BodyHandlers.ofString(),
        ).body(),
    ) as JsonObject
    val challengeTokenCall = reportBefore["challenge_token_call"]!!.jsonPrimitive().content.toInt()
    direct.send(
        HttpRequest.newBuilder(URI.create("$baseUrl/__conformance/reset")).POST(HttpRequest.BodyPublishers.noBody()).build(),
        HttpResponse.BodyHandlers.ofString(),
    )

    val client = LenGeasClient(
        HttpTransport(baseUrl),
        ScriptedTokenProvider(
            tokens["primary"]!!.jsonContent(),
            tokens["refreshed"]!!.jsonContent(),
            challengeTokenCall,
        ),
        sdkVersion,
    )
    val failures = mutableListOf<String>()
    for (step in scenario["steps"] as JsonArray) {
        val record = step as JsonObject
        val operation = record["operation"]!!.jsonContent()
        val stepNumber = record["step"]!!.jsonPrimitive().content.toInt()
        val key = "conformance-$scenarioId-$stepNumber"
        try {
            when (operation) {
                "negotiate_version" -> client.negotiateVersion()
                "read_state" -> {
                    val (_, etag) = client.readState(gameId, playerId)
                    if (etag != "\"state-v3\"") failures.add("step $stepNumber: unexpected etag")
                }
                "read_state_stale_if_match" -> expectError("state_conflict", failures, stepNumber) {
                    client.readState(gameId, playerId, "\"stale-v1\"")
                }
                "execute_action", "replay_action", "execute_conflict_action", "execute_retryable_action" -> {
                    val actionId = record["action_id"]!!.jsonContent()
                    val payload = record["payload"]?.let { canonicalize(it) } ?: "{}"
                    val expectedError = (record["expected_error_code"] as? JsonPrimitive)?.content
                    if (expectedError != null) {
                        expectError(expectedError, failures, stepNumber) {
                            client.executeAction(gameId, playerId, actionId, payload, key, profileId)
                        }
                    } else {
                        val receipt = client.executeAction(gameId, playerId, actionId, payload, key, profileId)
                        val expectedStatus = (record["expected_receipt_status"] as? JsonPrimitive)?.content ?: "committed"
                        if (receipt["status"]!!.jsonContent() != expectedStatus) {
                            failures.add("step $stepNumber: receipt status mismatch")
                        }
                    }
                }
                "paginate_items" -> {
                    val items = client.listAllItems(gameId, playerId)
                    val ids = items.map { it["item_id"]!!.jsonContent() }
                    if (ids != listOf("fixture_item_a", "fixture_item_b", "fixture_item_c")) {
                        failures.add("step $stepNumber: pagination mismatch")
                    }
                }
                "poll_operation" -> {
                    val result = client.pollOperation(gameId, playerId, "fixture-operation")
                    val terminal = record["expected_terminal_status"]!!.jsonContent()
                    if (result["status"]!!.jsonContent() != terminal) {
                        failures.add("step $stepNumber: operation status mismatch")
                    }
                }
                "token_refresh_read_state" -> {
                    val (state, _) = client.readState(gameId, playerId)
                    val expectedVersion = record["expected_state_version"]!!.jsonPrimitive().content.toInt()
                    if ((state["state_version"] as JsonPrimitive).content.toInt() != expectedVersion) {
                        failures.add("step $stepNumber: state version mismatch")
                    }
                }
                "read_missing_receipt" -> expectError("resource_not_found", failures, stepNumber) {
                    client.readReceipt(gameId, playerId, "fixture-missing-receipt")
                }
                else -> failures.add("step $stepNumber: unknown operation $operation")
            }
        } catch (error: ApiError) {
            failures.add("step $stepNumber: unexpected ApiError ${error.code}")
        }
    }

    val final = Json.parseToJsonElement(
        direct.send(
            HttpRequest.newBuilder(URI.create("$baseUrl/__conformance/report")).GET().build(),
            HttpResponse.BodyHandlers.ofString(),
        ).body(),
    ) as JsonObject
    val observed = final["observed"] as JsonArray
    val expected = final["expected"] as JsonArray
    val mismatches = mutableListOf<String>()
    for (index in 0 until maxOf(observed.size, expected.size)) {
        val got = observed.getOrNull(index)?.toString() ?: "null"
        val want = expected.getOrNull(index)?.toString() ?: "null"
        if (got != want) {
            mismatches.add("index $index")
        }
    }
    val status = if (mismatches.isEmpty() && failures.isEmpty()) "pass" else "fail"
    val payload = JsonObject(
        linkedMapOf(
            "language" to JsonPrimitive("kotlin"),
            "scenario_id" to JsonPrimitive(scenarioId),
            "status" to JsonPrimitive(status),
            "observed_requests" to JsonPrimitive(observed.size),
            "expected_requests" to JsonPrimitive(expected.size),
            "mismatches" to JsonArray(mismatches.map { JsonPrimitive(it) }),
        ),
    )
    println(Json.encodeToString(JsonObject.serializer(), payload))
    if (status == "fail") {
        kotlin.system.exitProcess(1)
    }
}

private fun expectError(code: String, failures: MutableList<String>, step: Int, block: () -> Any) {
    try {
        block()
        failures.add("step $step: expected error $code but the call succeeded")
    } catch (error: ApiError) {
        if (error.code != code) {
            failures.add("step $step: expected error $code, got ${error.code}")
        }
    }
}

private fun kotlinx.serialization.json.JsonElement.jsonContent(): String =
    (this as JsonPrimitive).content

private fun kotlinx.serialization.json.JsonElement.jsonPrimitive(): JsonPrimitive =
    this as JsonPrimitive

private fun findRoot(): String {
    var directory = java.nio.file.Path.of(System.getProperty("user.dir")).toAbsolutePath()
    while (!java.nio.file.Files.exists(directory.resolve("pnpm-workspace.yaml"))) {
        directory = directory.parent ?: return System.getProperty("user.dir")
    }
    return directory.toString()
}
