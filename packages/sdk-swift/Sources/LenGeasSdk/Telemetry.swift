import Foundation

/// Optional observability callbacks; the SDK never requires them.
public protocol TelemetryHooks: Sendable {
    func onRequest(method: String, path: String)
    func onResponse(method: String, path: String, status: Int, elapsedMs: Int)
    func onRetry(attempt: Int, delayMs: Int, reason: String)
    func onError(code: String, message: String)
}

public struct NoTelemetry: TelemetryHooks {
    public init() {}
    public func onRequest(method: String, path: String) {}
    public func onResponse(method: String, path: String, status: Int, elapsedMs: Int) {}
    public func onRetry(attempt: Int, delayMs: Int, reason: String) {}
    public func onError(code: String, message: String) {}
}

public final class InMemoryTelemetry: TelemetryHooks, @unchecked Sendable {
    public private(set) var requestEvents: [String] = []
    public private(set) var responseEvents: [String] = []
    public private(set) var retryEvents: [String] = []
    public private(set) var errorEvents: [String] = []
    private let lock = NSLock()

    public init() {}

    public func onRequest(method: String, path: String) {
        lock.lock()
        defer { lock.unlock() }
        requestEvents.append("\(method) \(path)")
    }

    public func onResponse(method: String, path: String, status: Int, elapsedMs: Int) {
        lock.lock()
        defer { lock.unlock() }
        responseEvents.append("\(method) \(path) \(status) \(elapsedMs)")
    }

    public func onRetry(attempt: Int, delayMs: Int, reason: String) {
        lock.lock()
        defer { lock.unlock() }
        retryEvents.append("\(attempt) \(delayMs) \(reason)")
    }

    public func onError(code: String, message: String) {
        lock.lock()
        defer { lock.unlock() }
        errorEvents.append("\(code) \(message)")
    }
}
