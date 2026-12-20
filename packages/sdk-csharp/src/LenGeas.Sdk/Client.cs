using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace LenGeas.Sdk;

/// <summary>One HTTP round trip; implementations must not retry internally.</summary>
public interface ITransport
{
    Task<TransportResponse> RequestAsync(
        string method,
        string url,
        IReadOnlyDictionary<string, string> headers,
        string? body);
}

public sealed record TransportResponse(
    int Status,
    IReadOnlyDictionary<string, string> Headers,
    JsonElement Body);

public sealed class HttpTransport : ITransport
{
    private readonly HttpClient client;

    public HttpTransport(string baseUrl)
    {
        if (!baseUrl.StartsWith("http://", StringComparison.Ordinal)
            && !baseUrl.StartsWith("https://", StringComparison.Ordinal))
        {
            throw new ArgumentException("base_url_invalid");
        }
        client = new HttpClient { BaseAddress = new Uri(baseUrl.TrimEnd('/')) };
    }

    public async Task<TransportResponse> RequestAsync(
        string method,
        string url,
        IReadOnlyDictionary<string, string> headers,
        string? body)
    {
        using var request = new HttpRequestMessage(new HttpMethod(method), url);
        foreach (var (key, value) in headers)
        {
            request.Headers.TryAddWithoutValidation(key, value);
        }
        if (body is not null)
        {
            request.Content = new StringContent(body, Encoding.UTF8, "application/json");
        }
        using var response = await client.SendAsync(request);
        var responseHeaders = new Dictionary<string, string>();
        foreach (var (key, value) in response.Headers)
        {
            responseHeaders[key.ToLowerInvariant()] = string.Join(",", value);
        }
        foreach (var (key, value) in response.Content.Headers)
        {
            responseHeaders[key.ToLowerInvariant()] = string.Join(",", value);
        }
        var raw = await response.Content.ReadAsStringAsync();
        JsonElement parsed = default;
        try
        {
            using var document = JsonDocument.Parse(raw);
            parsed = document.RootElement.Clone();
        }
        catch (JsonException)
        {
            parsed = JsonDocument.Parse("{}").RootElement.Clone();
        }
        return new TransportResponse((int)response.StatusCode, responseHeaders, parsed);
    }
}

/// <summary>The LenGeas platform REST client.</summary>
public sealed class LenGeasClient
{
    private readonly ITransport transport;
    private readonly ITokenProvider tokenProvider;
    private readonly ITelemetryHooks telemetry;
    private readonly Func<int, Task> delayer;
    private readonly string sdkVersion;
    private bool negotiated;

    public LenGeasClient(
        ITransport transport,
        ITokenProvider tokenProvider,
        string sdkVersion = "0.1.0",
        ITelemetryHooks? telemetry = null,
        Func<int, Task>? delayer = null)
    {
        this.transport = transport;
        this.tokenProvider = tokenProvider;
        this.sdkVersion = sdkVersion;
        this.telemetry = telemetry ?? new NoTelemetry();
        this.delayer = delayer ?? (_ => Task.CompletedTask);
    }

    private static string CanonicalBody(string payloadJson) => payloadJson;

    private async Task<TransportResponse> RequestOnceAsync(
        string method,
        string path,
        IReadOnlyDictionary<string, string>? extraHeaders = null,
        string? body = null)
    {
        var headers = new Dictionary<string, string>
        {
            [Catalog.AuthHeader] = $"{Catalog.AuthScheme} {await tokenProvider.TokenAsync()}",
            [Catalog.SdkVersionHeader] = sdkVersion,
            [Catalog.VersionHeader] = Catalog.ApiVersion,
        };
        if (extraHeaders is not null)
        {
            foreach (var (key, value) in extraHeaders)
            {
                headers[key] = value;
            }
        }
        telemetry.OnRequest(method, path);
        var started = Stopwatch.StartNew();
        var response = await transport.RequestAsync(method, path, headers, body);
        telemetry.OnResponse(method, path, response.Status, (int)started.Elapsed.TotalMilliseconds);
        return response;
    }

    private async Task<TransportResponse> RequestAsync(
        string method,
        string path,
        IReadOnlyDictionary<string, string>? extraHeaders = null,
        string? body = null)
    {
        await EnsureNegotiatedAsync();
        var attempt = 1;
        while (true)
        {
            var response = await RequestOnceAsync(method, path, extraHeaders, body);
            if (response.Status < 400)
            {
                return response;
            }
            string code = "";
            if (response.Body.ValueKind == JsonValueKind.Object
                && response.Body.TryGetProperty("error", out var errorNode)
                && errorNode.ValueKind == JsonValueKind.Object
                && errorNode.TryGetProperty("code", out var codeNode))
            {
                code = codeNode.GetString() ?? "";
            }
            if (response.Status == 401 && attempt == 1)
            {
                attempt++;
                continue;
            }
            int? retryAfterMs = null;
            if (response.Headers.TryGetValue(Catalog.RetryAfterHeader.ToLowerInvariant(), out var retryAfter)
                && int.TryParse(retryAfter, out var seconds))
            {
                retryAfterMs = seconds * 1000;
            }
            var decision = Retry.Classify(attempt, response.Status, code, retryAfterMs);
            if (!decision.Retryable)
            {
                var error = ErrorParser.Parse(response.Body, response.Status);
                telemetry.OnError(error.Code, error.Message);
                throw error;
            }
            telemetry.OnRetry(decision.Attempt, decision.DelayMs, decision.Reason);
            await delayer(decision.DelayMs);
            attempt++;
        }
    }

    private async Task EnsureNegotiatedAsync()
    {
        if (negotiated)
        {
            return;
        }
        var response = await RequestOnceAsync("GET", $"{Catalog.BasePath}/version");
        ValidateServerVersion(response.Body, response.Status);
        negotiated = true;
    }

    private void ValidateServerVersion(JsonElement body, int status)
    {
        var serverVersion = body.ValueKind == JsonValueKind.Object
            && body.TryGetProperty("api_version", out var versionNode)
            ? versionNode.GetString() ?? ""
            : "";
        var major = serverVersion.Contains('.') && int.TryParse(serverVersion.Split('.')[0], out var parsed)
            ? parsed
            : -1;
        if (status != 200 || major != Catalog.Supported.Major)
        {
            throw new ApiError("version_not_supported", "Server major version is not supported.", status, false);
        }
    }

    public async Task<JsonElement> NegotiateVersionAsync()
    {
        if (negotiated)
        {
            return JsonDocument.Parse($"{{\"api_version\":\"{Catalog.ApiVersion}\"}}").RootElement;
        }
        var response = await RequestOnceAsync("GET", $"{Catalog.BasePath}/version");
        ValidateServerVersion(response.Body, response.Status);
        negotiated = true;
        return response.Body;
    }

    public async Task<(JsonElement Body, string Etag)> ReadStateAsync(
        string gameId, string playerId, string? ifMatch = null)
    {
        var path = Catalog.Paths["read_state"].Template
            .Replace("{game_id}", gameId)
            .Replace("{player_id}", playerId);
        var headers = new Dictionary<string, string>();
        if (ifMatch is not null)
        {
            headers[Catalog.IfMatchHeader] = ifMatch;
        }
        var response = await RequestAsync("GET", path, headers);
        var etag = response.Headers.TryGetValue(Catalog.EtagHeader.ToLowerInvariant(), out var value) ? value : "";
        return (response.Body, etag);
    }

    public async Task<JsonElement> ExecuteActionAsync(
        string gameId,
        string playerId,
        string actionId,
        string payloadJson,
        string idempotencyKey,
        string gameProfileId,
        int expectedStateVersion = 0)
    {
        if (string.IsNullOrEmpty(idempotencyKey))
        {
            throw new ArgumentException("idempotency_key_required");
        }
        var path = Catalog.Paths["execute_action"].Template
            .Replace("{game_id}", gameId)
            .Replace("{player_id}", playerId)
            .Replace("{action_id}", actionId);
        var body = CanonicalBody(
            $"{{\"expected_state_version\":{expectedStateVersion},"
            + $"\"game_profile_id\":{JsonSerializer.Serialize(gameProfileId)},"
            + $"\"payload\":{payloadJson}}}");
        var response = await RequestAsync(
            "POST",
            path,
            new Dictionary<string, string> { [Catalog.IdempotencyHeader] = idempotencyKey },
            body);
        return response.Body;
    }

    public async Task<JsonElement> ReadReceiptAsync(string gameId, string playerId, string receiptId)
    {
        var path = Catalog.Paths["read_receipt"].Template
            .Replace("{game_id}", gameId)
            .Replace("{player_id}", playerId)
            .Replace("{receipt_id}", receiptId);
        var response = await RequestAsync("GET", path);
        return response.Body;
    }

    public async Task<JsonElement> PollOperationAsync(
        string gameId, string playerId, string operationId, int maxPolls = 10)
    {
        var path = Catalog.Paths["read_operation"].Template
            .Replace("{game_id}", gameId)
            .Replace("{player_id}", playerId)
            .Replace("{operation_id}", operationId);
        var terminal = Catalog.OperationStatuses.Where(status => status != "queued" && status != "running").ToHashSet();
        for (var index = 0; index < maxPolls; index++)
        {
            var response = await RequestAsync("GET", path);
            if (response.Status == 200
                && response.Body.ValueKind == JsonValueKind.Object
                && response.Body.TryGetProperty("status", out var statusNode)
                && statusNode.ValueKind == JsonValueKind.String
                && statusNode.GetString() is string statusText
                && terminal.Contains(statusText))
            {
                return response.Body;
            }
            await delayer(1);
        }
        throw new ApiError("operation_polling_timeout", "The operation did not finish.", 504, false);
    }

    public async Task<List<Dictionary<string, JsonElement>>> ListAllItemsAsync(string gameId, string playerId)
    {
        var base_ = Catalog.Paths["list_items"].Template
            .Replace("{game_id}", gameId)
            .Replace("{player_id}", playerId);
        var collected = new List<Dictionary<string, JsonElement>>();
        Cursor? cursor = null;
        while (true)
        {
            var path = cursor is null
                ? base_
                : $"{base_}?{Catalog.CursorParameter}={Uri.EscapeDataString(cursor.Value)}";
            var response = await RequestAsync("GET", path);
            var page = Pagination.ReadPage(response.Body);
            collected.AddRange(page.Items);
            cursor = page.NextCursor;
            if (cursor is null)
            {
                return collected;
            }
        }
    }
}
