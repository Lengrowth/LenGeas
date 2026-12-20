import Foundation

/// One domain fact in past tense with identity and causation metadata.
public struct EventEnvelope {
    public let eventId: String
    public let type: String
    public let occurredAt: String
    public let gameId: String
    public let playerId: String
    public let subjectId: String
    public let correlationId: String
    public let causationId: String
    public let payload: [String: Any]

    public var knownType: Bool { LenGeasCatalog.eventTypes.contains(type) }
}

public struct EventEnvelopeError: Error {}

public enum Events {
    public static func parse(_ body: [String: Any]) throws -> EventEnvelope {
        guard let eventId = body["event_id"] as? String, !eventId.isEmpty,
              let type = body["type"] as? String, !type.isEmpty else {
                throw EventEnvelopeError()
        }
        func text(_ name: String) -> String { body[name] as? String ?? "" }
        return EventEnvelope(
            eventId: eventId,
            type: type,
            occurredAt: text("occurred_at"),
            gameId: text("game_id"),
            playerId: text("player_id"),
            subjectId: text("subject_id"),
            correlationId: text("correlation_id"),
            causationId: text("causation_id"),
            payload: body["payload"] as? [String: Any] ?? [:]
        )
    }
}
