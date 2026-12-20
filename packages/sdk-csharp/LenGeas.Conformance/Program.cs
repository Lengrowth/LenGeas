using System.Text.Json;
using LenGeas.Sdk;

namespace LenGeas.Conformance;

/// <summary>
/// Runs the language-neutral SDK conformance scenario through the C# SDK and
/// prints one parity JSON line on stdout.
/// </summary>
public static class Program
{
    private sealed class ScriptedTokenProvider : ITokenProvider
    {
        private readonly string primary;
        private readonly string refreshed;
        private readonly int switchAfter;
        private int calls;

        public ScriptedTokenProvider(string primary, string refreshed, int switchAfter)
        {
            this.primary = primary;
            this.refreshed = refreshed;
            this.switchAfter = switchAfter;
        }

        public Task<string> TokenAsync()
        {
            calls++;
            return Task.FromResult(calls <= switchAfter ? primary : refreshed);
        }
    }

    public static async Task<int> Main(string[] args)
    {
        var baseUrl = args.Length > 0 ? args[0] : "http://127.0.0.1:8788";
        var scenarioPath = Path.Combine(FindRoot(), "tests", "contract", "sdk-conformance", "scenarios.json");
        using var document = JsonDocument.Parse(await File.ReadAllTextAsync(scenarioPath));
        var scenario = document.RootElement;
        var scenarioId = scenario.GetProperty("scenario_id").GetString() ?? "";
        var gameId = scenario.GetProperty("game_id").GetString() ?? "";
        var playerId = scenario.GetProperty("player_id").GetString() ?? "";
        var profileId = scenario.GetProperty("game_profile_id").GetString() ?? "";
        var tokens = scenario.GetProperty("tokens");
        var sdkVersion = scenario.GetProperty("sdk_version").GetString() ?? "0.1.0";

        using var probe = new HttpClient { BaseAddress = new Uri(baseUrl) };
        using var reportResponse = await probe.GetAsync("/__conformance/report");
        var reportBody = JsonDocument.Parse(await reportResponse.Content.ReadAsStringAsync()).RootElement;
        var challengeTokenCall = reportBody.GetProperty("challenge_token_call").GetInt32();
        using var resetResponse = await probe.PostAsync("/__conformance/reset", null);
        resetResponse.EnsureSuccessStatusCode();

        var transport = new HttpTransport(baseUrl);
        var client = new LenGeasClient(
            transport,
            new ScriptedTokenProvider(
                tokens.GetProperty("primary").GetString() ?? "",
                tokens.GetProperty("refreshed").GetString() ?? "",
                challengeTokenCall),
            sdkVersion);

        var failures = new List<string>();
        foreach (var step in scenario.GetProperty("steps").EnumerateArray())
        {
            var operation = step.GetProperty("operation").GetString() ?? "";
            var stepNumber = step.GetProperty("step").GetInt32();
            var key = $"conformance-{scenarioId}-{stepNumber}";
            try
            {
                switch (operation)
                {
                    case "negotiate_version":
                        await client.NegotiateVersionAsync();
                        break;
                    case "read_state":
                        var (_, etag) = await client.ReadStateAsync(gameId, playerId);
                        if (etag != "\"state-v3\"")
                        {
                            failures.Add($"step {stepNumber}: unexpected etag {etag}");
                        }
                        break;
                    case "read_state_stale_if_match":
                        await ExpectErrorAsync(
                            async () => await client.ReadStateAsync(gameId, playerId, "\"stale-v1\""),
                            "state_conflict",
                            failures,
                            stepNumber);
                        break;
                    case "execute_action":
                    case "replay_action":
                    case "execute_conflict_action":
                    case "execute_retryable_action":
                        var actionId = step.GetProperty("action_id").GetString() ?? "";
                        var payloadJson = step.TryGetProperty("payload", out var stepPayload)
                            ? Canonicalize(stepPayload)
                            : "{}";
                        if (step.TryGetProperty("expected_error_code", out var errorCode))
                        {
                            await ExpectErrorAsync(
                                async () => await client.ExecuteActionAsync(
                                    gameId, playerId, actionId, payloadJson, key, profileId),
                                errorCode.GetString() ?? "",
                                failures,
                                stepNumber);
                        }
                        else
                        {
                            var receipt = await client.ExecuteActionAsync(
                                gameId, playerId, actionId, payloadJson, key, profileId);
                            var expectedReceipt = step.TryGetProperty(
                                "expected_receipt_status", out var receiptStatus)
                                ? receiptStatus.GetString()
                                : "committed";
                            if (receipt.GetProperty("status").GetString() != expectedReceipt)
                            {
                                failures.Add($"step {stepNumber}: receipt status mismatch");
                            }
                        }
                        break;
                    case "paginate_items":
                        var items = await client.ListAllItemsAsync(gameId, playerId);
                        var ids = items
                            .Select(item => item.TryGetValue("item_id", out var idNode) ? idNode.GetString() : "")
                            .ToList();
                        if (!ids.SequenceEqual(new[] { "fixture_item_a", "fixture_item_b", "fixture_item_c" }))
                        {
                            failures.Add($"step {stepNumber}: pagination mismatch {string.Join(",", ids)}");
                        }
                        break;
                    case "poll_operation":
                        var result = await client.PollOperationAsync(gameId, playerId, "fixture-operation");
                        var terminal = step.GetProperty("expected_terminal_status").GetString();
                        if (result.GetProperty("status").GetString() != terminal)
                        {
                            failures.Add($"step {stepNumber}: operation status mismatch");
                        }
                        break;
                    case "token_refresh_read_state":
                        var (state, _) = await client.ReadStateAsync(gameId, playerId);
                        var expectedVersion = step.GetProperty("expected_state_version").GetInt32();
                        if (state.GetProperty("state_version").GetInt32() != expectedVersion)
                        {
                            failures.Add($"step {stepNumber}: state version mismatch");
                        }
                        break;
                    case "read_missing_receipt":
                        await ExpectErrorAsync(
                            async () => await client.ReadReceiptAsync(gameId, playerId, "fixture-missing-receipt"),
                            "resource_not_found",
                            failures,
                            stepNumber);
                        break;
                    default:
                        failures.Add($"step {stepNumber}: unknown operation {operation}");
                        break;
                }
            }
            catch (ApiError error)
            {
                failures.Add($"step {stepNumber}: unexpected ApiError {error.Code}");
            }
        }

        using var finalResponse = await probe.GetAsync("/__conformance/report");
        var final = JsonDocument.Parse(await finalResponse.Content.ReadAsStringAsync()).RootElement;
        var mismatches = new List<object>();
        var observed = final.GetProperty("observed").EnumerateArray().ToList();
        var expected = final.GetProperty("expected").EnumerateArray().ToList();
        for (var index = 0; index < Math.Max(observed.Count, expected.Count); index++)
        {
            var got = index < observed.Count ? observed[index].GetRawText() : "null";
            var want = index < expected.Count ? expected[index].GetRawText() : "null";
            if (got != want)
            {
                mismatches.Add(new { index, observed = got, expected = want });
            }
        }
        var status = mismatches.Count == 0 && failures.Count == 0 ? "pass" : "fail";
        var payload = JsonSerializer.Serialize(new
        {
            language = "csharp",
            scenario_id = scenarioId,
            status,
            observed_requests = observed.Count,
            expected_requests = expected.Count,
            mismatches,
            failures,
        });
        Console.WriteLine(payload);
        return status == "pass" ? 0 : 1;
    }

    private static async Task ExpectErrorAsync(
        Func<Task> operation, string code, List<string> failures, int step)
    {
        try
        {
            await operation();
            failures.Add($"step {step}: expected error {code} but the call succeeded");
        }
        catch (ApiError error)
        {
            if (error.Code != code)
            {
                failures.Add($"step {step}: expected error {code}, got {error.Code}");
            }
        }
    }

    private static string Canonicalize(JsonElement payload)
    {
        using var stream = new MemoryStream();
        using (var writer = new Utf8JsonWriter(stream))
        {
            WriteCanonical(writer, payload);
        }
        return System.Text.Encoding.UTF8.GetString(stream.ToArray());
    }

    private static void WriteCanonical(Utf8JsonWriter writer, JsonElement element)
    {
        switch (element.ValueKind)
        {
            case JsonValueKind.Object:
                writer.WriteStartObject();
                foreach (var property in element.EnumerateObject().OrderBy(property => property.Name))
                {
                    writer.WritePropertyName(property.Name);
                    WriteCanonical(writer, property.Value);
                }
                writer.WriteEndObject();
                break;
            case JsonValueKind.Array:
                writer.WriteStartArray();
                foreach (var item in element.EnumerateArray())
                {
                    WriteCanonical(writer, item);
                }
                writer.WriteEndArray();
                break;
            default:
                element.WriteTo(writer);
                break;
        }
    }

    private static string FindRoot()
    {
        var directory = new DirectoryInfo(AppContext.BaseDirectory);
        while (directory is not null && !File.Exists(Path.Combine(directory.FullName, "pnpm-workspace.yaml")))
        {
            directory = directory.Parent;
        }
        return directory?.FullName ?? Environment.CurrentDirectory;
    }
}
