package dev.lengeas.sdk

/** Whether one failed attempt may be retried and how long to wait. */
data class RetryDecision(
    val retryable: Boolean,
    val delayMs: Long,
    val attempt: Int,
    val reason: String,
)

object Retry {
    fun classify(attempt: Int, httpStatus: Int, code: String?, retryAfterMs: Long?): RetryDecision {
        val codeRetryable = code?.let { Catalog.ERROR_CODES[it]?.retryable } ?: false
        val statusRetryable = Catalog.RETRY_POLICY.retryOnStatuses.contains(httpStatus)
        if ((!codeRetryable && !statusRetryable) || attempt >= Catalog.RETRY_POLICY.maxAttempts) {
            return RetryDecision(false, 0, attempt, "not_retryable")
        }
        var delay = minOf(
            Catalog.RETRY_POLICY.initialDelayMs *
                Catalog.RETRY_POLICY.backoffMultiplier.toDouble().pow(attempt - 1),
            Catalog.RETRY_POLICY.maxDelayMs.toDouble(),
        ).toLong()
        if (retryAfterMs != null && Catalog.RETRY_POLICY.respectRetryAfter) {
            delay = maxOf(delay, minOf(retryAfterMs, Catalog.RETRY_POLICY.maxDelayMs))
        }
        return RetryDecision(true, delay, attempt, "retryable")
    }

    private fun Double.pow(exponent: Int): Double {
        var result = 1.0
        repeat(exponent) { result *= this }
        return result
    }
}
