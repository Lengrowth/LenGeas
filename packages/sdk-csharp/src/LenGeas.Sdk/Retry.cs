namespace LenGeas.Sdk;

/// <summary>Whether one failed attempt may be retried and how long to wait.</summary>
public sealed record RetryDecision(bool Retryable, int DelayMs, int Attempt, string Reason);

public static class Retry
{
    public static RetryDecision Classify(int attempt, int httpStatus, string? code, int? retryAfterMs)
    {
        var codeRetryable = code is not null
            && Catalog.ErrorCodes.TryGetValue(code, out var entry)
            && entry.Retryable;
        var statusRetryable = Catalog.Retry.RetryOnStatuses.Contains(httpStatus);
        if ((!codeRetryable && !statusRetryable) || attempt >= Catalog.Retry.MaxAttempts)
        {
            return new RetryDecision(false, 0, attempt, "not_retryable");
        }
        var delay = Math.Min(
            Catalog.Retry.InitialDelayMs * (int)Math.Pow(Catalog.Retry.BackoffMultiplier, attempt - 1),
            Catalog.Retry.MaxDelayMs);
        if (retryAfterMs.HasValue && Catalog.Retry.RespectRetryAfter)
        {
            delay = Math.Max(delay, Math.Min(retryAfterMs.Value, Catalog.Retry.MaxDelayMs));
        }
        return new RetryDecision(true, delay, attempt, "retryable");
    }
}
