using System.Text.Json;

namespace LenGeas.Sdk;

/// <summary>One queued client action waiting for durable server execution.</summary>
public sealed record JournalEntry(
    string JournalId,
    string ActionId,
    string PayloadJson,
    string IdempotencyKey,
    string CreatedAt,
    string Status)
{
    public static JournalEntry Create(string journalId, string actionId, string payloadJson) => new(
        journalId,
        actionId,
        payloadJson,
        $"journal:{journalId}",
        DateTimeOffset.UtcNow.ToString("o"),
        "pending");
}

/// <summary>Append-only local journal; committed entries are never rewritten.</summary>
public sealed class OfflineJournal
{
    private readonly Dictionary<string, JournalEntry> entries = new();
    private readonly List<string> order = new();

    public void Append(JournalEntry entry)
    {
        if (string.IsNullOrEmpty(entry.JournalId) || string.IsNullOrEmpty(entry.ActionId))
        {
            throw new InvalidOperationException("journal_entry_invalid");
        }
        if (entries.ContainsKey(entry.JournalId))
        {
            throw new InvalidOperationException("journal_entry_duplicate");
        }
        entries[entry.JournalId] = entry;
        order.Add(entry.JournalId);
    }

    public IReadOnlyList<JournalEntry> Pending() =>
        order.Select(key => entries[key]).Where(entry => entry.Status == "pending").ToList();

    public JournalEntry Mark(string journalId, string status)
    {
        if (!entries.TryGetValue(journalId, out var entry))
        {
            throw new InvalidOperationException("journal_entry_not_found");
        }
        if (entry.Status != "pending")
        {
            throw new InvalidOperationException("journal_entry_not_pending");
        }
        var updated = entry with { Status = status };
        entries[journalId] = updated;
        return updated;
    }

    public IReadOnlyList<JournalEntry> List() => order.Select(key => entries[key]).ToList();

    public string Serialize() => JsonSerializer.Serialize(List());

    public void Load(string payload)
    {
        var rows = JsonSerializer.Deserialize<List<JournalEntry>>(payload);
        if (rows is null)
        {
            throw new InvalidOperationException("journal_payload_invalid");
        }
        foreach (var row in rows)
        {
            Append(row);
        }
    }
}
