using System.Security.Cryptography;

namespace LenGeas.Sdk;

/// <summary>Idempotency key helpers for value-changing commands.</summary>
public static class Idempotency
{
    public static string NewKey() => $"idem-{Convert.ToHexString(RandomNumberGenerator.GetBytes(16)).ToLowerInvariant()}";

    public static string CommandFingerprint(string actionId, string payloadJson)
    {
        var bytes = System.Text.Encoding.UTF8.GetBytes($"{{\"action_id\":{JsonQuote(actionId)},\"payload\":{payloadJson}}}");
        return Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant()[..16];
    }

    private static string JsonQuote(string value) => System.Text.Json.JsonSerializer.Serialize(value);
}
