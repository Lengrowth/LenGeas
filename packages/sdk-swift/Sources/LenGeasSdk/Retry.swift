import Foundation

/// Whether one failed attempt may be retried and how long to wait.
public struct RetryDecision: Sendable {
    public let retryable: Bool
    public let delayMs: Int
    public let attempt: Int
    public let reason: String
}

public enum Retry {
    public static func classify(
        attempt: Int,
        httpStatus: Int,
        code: String?,
        retryAfterMs: Int?
    ) -> RetryDecision {
        let codeRetryable = code.flatMap { LenGeasCatalog.errorCodes[$0]?.retryable } ?? false
        let statusRetryable = LenGeasCatalog.retryPolicy.retryOnStatuses.contains(httpStatus)
        if (!codeRetryable && !statusRetryable) || attempt >= LenGeasCatalog.retryPolicy.maxAttempts {
            return RetryDecision(retryable: false, delayMs: 0, attempt: attempt, reason: "not_retryable")
        }
        var delay = min(
            Int(Double(LenGeasCatalog.retryPolicy.initialDelayMs)
                * pow(Double(LenGeasCatalog.retryPolicy.backoffMultiplier), Double(attempt - 1))),
            LenGeasCatalog.retryPolicy.maxDelayMs
        )
        if let retryAfterMs, LenGeasCatalog.retryPolicy.respectRetryAfter {
            delay = max(delay, min(retryAfterMs, LenGeasCatalog.retryPolicy.maxDelayMs))
        }
        return RetryDecision(retryable: true, delayMs: delay, attempt: attempt, reason: "retryable")
    }
}
