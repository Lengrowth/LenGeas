using System.Text.Json;

namespace LenGeas.Sdk;

/// <summary>A LenGeas API error envelope with a stable code and retry flag.</summary>
public sealed class ApiError : Exception
{
    public string Code { get; }
    public int HttpStatus { get; }
    public bool Retryable { get; }
    public string RequestId { get; }

    public ApiError(string code, string message, int httpStatus, bool retryable, string requestId = "")
        : base($"{code}: {message}")
    {
        Code = code;
        HttpStatus = httpStatus;
        Retryable = retryable;
        RequestId = requestId;
    }
}

public static class ErrorParser
{
    public static ApiError Parse(JsonElement body, int fallbackStatus)
    {
        if (body.ValueKind != JsonValueKind.Object || !body.TryGetProperty("error", out var envelope) || envelope.ValueKind != JsonValueKind.Object)
        {
            return new ApiError("unknown_error", "The server returned an unstructured error.", fallbackStatus, false);
        }
        var code = envelope.TryGetProperty("code", out var codeNode) && codeNode.ValueKind == JsonValueKind.String
            ? codeNode.GetString() ?? "unknown_error"
            : "unknown_error";
        var message = envelope.TryGetProperty("message", out var messageNode) && messageNode.ValueKind == JsonValueKind.String
            ? messageNode.GetString() ?? ""
            : "";
        var requestId = envelope.TryGetProperty("request_id", out var requestNode) && requestNode.ValueKind == JsonValueKind.String
            ? requestNode.GetString() ?? ""
            : "";
        var known = Catalog.ErrorCodes.TryGetValue(code, out var found) ? found : null;
        return new ApiError(
            code,
            message,
            known?.HttpStatus ?? fallbackStatus,
            known?.Retryable ?? false,
            requestId);
    }
}
