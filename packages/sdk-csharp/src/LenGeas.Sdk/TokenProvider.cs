namespace LenGeas.Sdk;

/// <summary>Supabase token provider interface. The SDK never stores credentials.</summary>
public interface ITokenProvider
{
    /// <summary>Returns the current bearer credential; refreshes on demand.</summary>
    Task<string> TokenAsync();
}

public sealed class StaticTokenProvider : ITokenProvider
{
    private readonly string value;

    public StaticTokenProvider(string value)
    {
        if (string.IsNullOrEmpty(value))
        {
            throw new ArgumentException("token_value_required");
        }
        this.value = value;
    }

    public Task<string> TokenAsync() => Task.FromResult(value);
}
