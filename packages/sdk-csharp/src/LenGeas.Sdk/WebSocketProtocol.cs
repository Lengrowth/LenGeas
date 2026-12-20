using System.Text.Json;

namespace LenGeas.Sdk;

/// <summary>One typed protocol frame; transport wiring stays platform-specific.</summary>
public sealed class WebSocketFrame
{
    public string Frame { get; }
    public Dictionary<string, JsonElement> Body { get; }

    public WebSocketFrame(string frame, Dictionary<string, JsonElement> body)
    {
        if (!Catalog.WebSocketFrames.TryGetValue(frame, out var definition))
        {
            throw new InvalidOperationException("unknown_websocket_frame");
        }
        if (!definition.Fields.OrderBy(item => item).SequenceEqual(body.Keys.OrderBy(item => item)))
        {
            throw new InvalidOperationException("frame_fields_invalid");
        }
        Frame = frame;
        Body = body;
    }

    public string Encode()
    {
        using var stream = new MemoryStream();
        using (var writer = new Utf8JsonWriter(stream))
        {
            writer.WriteStartObject();
            writer.WriteString("frame", Frame);
            foreach (var key in Body.Keys.Order())
            {
                writer.WritePropertyName(key);
                writer.WriteRawValue(JsonSerializer.Serialize(Body[key]));
            }
            writer.WriteEndObject();
        }
        return System.Text.Encoding.UTF8.GetString(stream.ToArray());
    }
}

public static class WebSocketProtocol
{
    public static string Encode(string frame, Dictionary<string, JsonElement> body) => new WebSocketFrame(frame, body).Encode();

    public static WebSocketFrame Decode(string text)
    {
        JsonElement payload;
        try
        {
            payload = JsonSerializer.Deserialize<JsonElement>(text);
        }
        catch (JsonException)
        {
            throw new InvalidOperationException("frame_not_json");
        }
        if (payload.ValueKind != JsonValueKind.Object || !payload.TryGetProperty("frame", out var frameNode))
        {
            throw new InvalidOperationException("frame_invalid");
        }
        var frame = frameNode.GetString() ?? "";
        var body = new Dictionary<string, JsonElement>();
        foreach (var property in payload.EnumerateObject())
        {
            if (property.Name != "frame")
            {
                body[property.Name] = property.Value;
            }
        }
        return new WebSocketFrame(frame, body);
    }
}
