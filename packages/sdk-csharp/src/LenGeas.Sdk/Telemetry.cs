namespace LenGeas.Sdk;

/// <summary>Optional observability callbacks; the SDK never requires them.</summary>
public interface ITelemetryHooks
{
    void OnRequest(string method, string path);
    void OnResponse(string method, string path, int status, int elapsedMs);
    void OnRetry(int attempt, int delayMs, string reason);
    void OnError(string code, string message);
}

public sealed class NoTelemetry : ITelemetryHooks
{
    public void OnRequest(string method, string path) { }
    public void OnResponse(string method, string path, int status, int elapsedMs) { }
    public void OnRetry(int attempt, int delayMs, string reason) { }
    public void OnError(string code, string message) { }
}

public sealed class InMemoryTelemetry : ITelemetryHooks
{
    public List<string> RequestEvents { get; } = new();
    public List<string> ResponseEvents { get; } = new();
    public List<string> RetryEvents { get; } = new();
    public List<string> ErrorEvents { get; } = new();

    public void OnRequest(string method, string path) => RequestEvents.Add($"{method} {path}");

    public void OnResponse(string method, string path, int status, int elapsedMs) =>
        ResponseEvents.Add($"{method} {path} {status} {elapsedMs}");

    public void OnRetry(int attempt, int delayMs, string reason) =>
        RetryEvents.Add($"{attempt} {delayMs} {reason}");

    public void OnError(string code, string message) => ErrorEvents.Add($"{code} {message}");
}
