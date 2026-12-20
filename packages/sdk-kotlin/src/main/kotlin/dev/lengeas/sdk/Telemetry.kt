package dev.lengeas.sdk

/** Optional observability callbacks; the SDK never requires them. */
interface TelemetryHooks {
    fun onRequest(method: String, path: String)

    fun onResponse(method: String, path: String, status: Int, elapsedMs: Int)

    fun onRetry(attempt: Int, delayMs: Long, reason: String)

    fun onError(code: String, message: String)
}

class NoTelemetry : TelemetryHooks {
    override fun onRequest(method: String, path: String) {}

    override fun onResponse(method: String, path: String, status: Int, elapsedMs: Int) {}

    override fun onRetry(attempt: Int, delayMs: Long, reason: String) {}

    override fun onError(code: String, message: String) {}
}

class InMemoryTelemetry : TelemetryHooks {
    val requestEvents = mutableListOf<Pair<String, String>>()
    val responseEvents = mutableListOf<Triple<String, String, Int>>()
    val retryEvents = mutableListOf<Triple<Int, Long, String>>()
    val errorEvents = mutableListOf<Pair<String, String>>()

    override fun onRequest(method: String, path: String) {
        requestEvents.add(method to path)
    }

    override fun onResponse(method: String, path: String, status: Int, elapsedMs: Int) {
        responseEvents.add(Triple(method, path, status))
    }

    override fun onRetry(attempt: Int, delayMs: Long, reason: String) {
        retryEvents.add(Triple(attempt, delayMs, reason))
    }

    override fun onError(code: String, message: String) {
        errorEvents.add(code to message)
    }
}
