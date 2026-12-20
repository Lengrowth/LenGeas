using System.Text.Json;

namespace LenGeas.Sdk;

/// <summary>One domain fact in past tense with identity and causation metadata.</summary>
public sealed record EventEnvelope(
    string EventId,
    string Type,
    string OccurredAt,
    string GameId,
    string PlayerId,
    string SubjectId,
    string CorrelationId,
    string CausationId,
    Dictionary<string, JsonElement> Payload)
{
    public bool KnownType => Catalog.EventTypes.Contains(Type);
}

public static class Events
{
    public static EventEnvelope Parse(JsonElement body)
    {
        if (body.ValueKind != JsonValueKind.Object)
        {
            throw new InvalidOperationException("event_envelope_invalid");
        }
        var eventId = GetString(body, "event_id");
        var type = GetString(body, "type");
        if (string.IsNullOrEmpty(eventId) || string.IsNullOrEmpty(type))
        {
            throw new InvalidOperationException("event_envelope_invalid");
        }
        var payload = new Dictionary<string, JsonElement>();
        if (body.TryGetProperty("payload", out var payloadNode) && payloadNode.ValueKind == JsonValueKind.Object)
        {
            foreach (var property in payloadNode.EnumerateObject())
            {
                payload[property.Name] = property.Value;
            }
        }
        return new EventEnvelope(
            eventId,
            type,
            GetString(body, "occurred_at"),
            GetString(body, "game_id"),
            GetString(body, "player_id"),
            GetString(body, "subject_id"),
            GetString(body, "correlation_id"),
            GetString(body, "causation_id"),
            payload);
    }

    private static string GetString(JsonElement body, string name) =>
        body.TryGetProperty(name, out var node) && node.ValueKind == JsonValueKind.String
            ? node.GetString() ?? ""
            : "";
}
