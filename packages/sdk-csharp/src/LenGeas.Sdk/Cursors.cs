using System.Text.Json;

namespace LenGeas.Sdk;

/// <summary>An opaque server-issued pagination cursor; never decoded by clients.</summary>
public sealed class Cursor
{
    public string Value { get; }

    public Cursor(string value)
    {
        if (string.IsNullOrEmpty(value) || value.Length > 4096)
        {
            throw new ArgumentException("cursor_invalid");
        }
        Value = value;
    }
}

public sealed record Page(List<Dictionary<string, JsonElement>> Items, Cursor? NextCursor);

public static class Pagination
{
    public static Page ReadPage(JsonElement body)
    {
        if (body.ValueKind != JsonValueKind.Object
            || !body.TryGetProperty("items", out var items)
            || items.ValueKind != JsonValueKind.Array)
        {
            throw new InvalidOperationException("page_items_invalid");
        }
        var collected = new List<Dictionary<string, JsonElement>>();
        foreach (var item in items.EnumerateArray())
        {
            if (item.ValueKind == JsonValueKind.Object)
            {
                collected.Add(item.EnumerateObject().ToDictionary(property => property.Name, property => property.Value));
            }
        }
        Cursor? next = null;
        if (body.TryGetProperty("next_cursor", out var nextNode) && nextNode.ValueKind == JsonValueKind.String)
        {
            var raw = nextNode.GetString();
            if (!string.IsNullOrEmpty(raw))
            {
                next = new Cursor(raw);
            }
        }
        return new Page(collected, next);
    }
}
