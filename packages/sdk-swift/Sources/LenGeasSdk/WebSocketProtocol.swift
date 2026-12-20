import Foundation

public struct WebSocketProtocolError: Error, CustomStringConvertible {
    public let message: String
    public var description: String { message }

    public init(_ message: String) { self.message = message }
}

/// One typed protocol frame; transport wiring stays platform-specific.
public struct WebSocketFrame {
    public let frame: String
    public let body: [String: Any]

    public init(frame: String, body: [String: Any]) {
        guard let definition = LenGeasCatalog.webSocketFrames[frame] else {
            fatalError("unknown_websocket_frame")
        }
        guard Set(definition.fields) == Set(body.keys) else {
            fatalError("frame_fields_invalid")
        }
        self.frame = frame
        self.body = body
    }

    public var direction: String { LenGeasCatalog.webSocketFrames[frame]!.direction }

    public func encode() -> String {
        var payload: [String: Any] = ["frame": frame]
        for (key, value) in body {
            payload[key] = value
        }
        return canonicalJson(payload)
    }
}

public enum WebSocketProtocol {
    public static func encode(frame: String, body: [String: Any]) -> String {
        WebSocketFrame(frame: frame, body: body).encode()
    }

    public static func decode(text: String) throws -> WebSocketFrame {
        guard let data = text.data(using: .utf8),
              let payload = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let frame = payload["frame"] as? String else {
            throw WebSocketProtocolError("frame_invalid")
        }
        var body = payload
        body.removeValue(forKey: "frame")
        return WebSocketFrame(frame: frame, body: body)
    }
}

public func canonicalJson(_ value: Any) -> String {
    guard let data = try? JSONSerialization.data(
        withJSONObject: value, options: [.sortedKeys]
    ) else {
        return "{}"
    }
    return String(data: data, encoding: .utf8) ?? "{}"
}
