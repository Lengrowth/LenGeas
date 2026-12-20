// Generated LenGeas SDK catalog. Do not edit by hand.
// lengeas-sdk-generator 0.1.0
namespace LenGeas.Sdk;

public static class Catalog
{
    public const string ApiVersion = "1.0.0";
    public const string BasePath = "/api/v1";
    public const string AuthHeader = "Authorization";
    public const string AuthScheme = "Bearer";
    public const string IdempotencyHeader = "Idempotency-Key";
    public const string VersionHeader = "X-LenGeas-Api-Version";
    public const string SdkVersionHeader = "X-LenGeas-Sdk-Version";
    public const string RequestIdHeader = "X-Request-Id";
    public const string RetryAfterHeader = "Retry-After";
    public const string EtagHeader = "ETag";
    public const string IfMatchHeader = "If-Match";
    public const string CursorParameter = "cursor";

    public sealed record PathEntry(string Method, string Template, bool RequiresIdempotency);

    public static readonly IReadOnlyDictionary<string, PathEntry> Paths = new Dictionary<string, PathEntry>
    {
        ["read_state"] = new PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/state", false),
        ["execute_action"] = new PathEntry("POST", "/api/v1/games/{game_id}/players/{player_id}/actions/{action_id}", true),
        ["read_receipt"] = new PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/receipts/{receipt_id}", false),
        ["list_progression"] = new PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/progression", false),
        ["list_quests"] = new PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/quests", false),
        ["list_achievements"] = new PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/achievements", false),
        ["list_items"] = new PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/items", false),
        ["read_operation"] = new PathEntry("GET", "/api/v1/games/{game_id}/players/{player_id}/operations/{operation_id}", false),
        ["negotiate_version"] = new PathEntry("GET", "/api/v1/version", false),
    };

    public sealed record ErrorEntry(int HttpStatus, bool Retryable);

    public static readonly IReadOnlyDictionary<string, ErrorEntry> ErrorCodes = new Dictionary<string, ErrorEntry>
    {
        ["authentication_required"] = new ErrorEntry(401, false),
        ["authorization_denied"] = new ErrorEntry(403, false),
        ["resource_not_found"] = new ErrorEntry(404, false),
        ["state_conflict"] = new ErrorEntry(409, false),
        ["idempotency_conflict"] = new ErrorEntry(409, false),
        ["condition_failed"] = new ErrorEntry(409, false),
        ["quest_not_completed"] = new ErrorEntry(409, false),
        ["validation_failed"] = new ErrorEntry(422, false),
        ["condition_requirements_not_met"] = new ErrorEntry(422, false),
        ["rate_limited"] = new ErrorEntry(429, true),
        ["service_unavailable"] = new ErrorEntry(503, true),
        ["request_timeout"] = new ErrorEntry(504, true),
        ["unknown_error"] = new ErrorEntry(500, false),
    };

    public static readonly IReadOnlyList<string> OperationStatuses = new List<string> { "queued", "running", "succeeded", "failed" };

    public static readonly IReadOnlyList<string> EventTypes = new List<string> { "economy.action_committed.v1", "progression.node_unlocked.v1", "progression.node_completed.v1", "quest.started.v1", "quest.objective_completed.v1", "quest.completed.v1", "quest.claimed.v1", "achievement.progressed.v1", "achievement.unlocked.v1" };

    public sealed record FrameEntry(string Direction, IReadOnlyList<string> Fields);

    public static readonly IReadOnlyDictionary<string, FrameEntry> WebSocketFrames = new Dictionary<string, FrameEntry>
    {
        ["hello"] = new FrameEntry("client", new List<string> { "protocol_version", "token" }),
        ["welcome"] = new FrameEntry("server", new List<string> { "protocol_version", "session_id" }),
        ["subscribe"] = new FrameEntry("client", new List<string> { "topics" }),
        ["subscribed"] = new FrameEntry("server", new List<string> { "topics" }),
        ["event"] = new FrameEntry("server", new List<string> { "event" }),
        ["error"] = new FrameEntry("server", new List<string> { "error" }),
    };

    public sealed record RetryPolicy(
        int MaxAttempts,
        int InitialDelayMs,
        int MaxDelayMs,
        int BackoffMultiplier,
        IReadOnlyList<int> RetryOnStatuses,
        bool RespectRetryAfter);

    public static readonly RetryPolicy Retry = new RetryPolicy(5, 250, 8000, 2, new List<int> { 429, 503, 504 }, true);

    public sealed record Compatibility(
        int Major,
        int Minor,
        int Patch,
        string AdditiveOptionalResponseFields,
        string MajorMismatch);

    public static readonly Compatibility Supported = new Compatibility(1, 0, 0, "tolerated", "rejected");
}
