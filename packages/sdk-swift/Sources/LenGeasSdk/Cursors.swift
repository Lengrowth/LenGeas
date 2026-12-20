import Foundation

/// An opaque server-issued pagination cursor; never decoded by clients.
public struct Cursor {
    public let value: String

    public init(_ value: String) {
        precondition(!value.isEmpty && value.count <= 4096, "cursor_invalid")
        self.value = value
    }
}

public struct Page {
    public let items: [[String: Any]]
    public let nextCursor: Cursor?
}

public enum Pagination {
    public static func readPage(_ body: [String: Any]) -> Page {
        guard let items = body["items"] as? [[String: Any]] else {
            throwError("page_items_invalid")
        }
        var next: Cursor?
        if let raw = body["next_cursor"] as? String, !raw.isEmpty {
            next = Cursor(raw)
        }
        return Page(items: items, nextCursor: next)
    }

    private static func throwError(_ code: String) -> Never {
        fatalError(code)
    }
}
