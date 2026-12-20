import Foundation

/// Supabase token provider interface. The SDK never stores credentials.
public protocol TokenProvider: Sendable {
    /// Returns the current bearer credential; refreshes on demand.
    func token() async throws -> String
}

public struct StaticTokenProvider: TokenProvider {
    private let value: String

    public init(_ value: String) {
        precondition(!value.isEmpty, "token_value_required")
        self.value = value
    }

    public func token() async throws -> String { value }
}
