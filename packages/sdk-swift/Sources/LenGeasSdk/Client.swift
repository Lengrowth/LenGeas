import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// One HTTP round trip; implementations must not retry internally.
public protocol Transport: Sendable {
    func request(
        _ method: String,
        _ url: String,
        _ headers: [String: String],
        _ body: String?
    ) async throws -> TransportResponse
}

public struct TransportResponse {
    public let status: Int
    public let headers: [String: String]
    public let body: [String: Any]
}

public struct UrlSessionTransport: Transport {
    private let baseUrl: String

    public init(baseUrl: String) {
        precondition(baseUrl.hasPrefix("http://") || baseUrl.hasPrefix("https://"), "base_url_invalid")
        self.baseUrl = baseUrl.hasSuffix("/") ? String(baseUrl.dropLast()) : baseUrl
    }

    public func request(
        _ method: String,
        _ url: String,
        _ headers: [String: String],
        _ body: String?
    ) async throws -> TransportResponse {
        var request = URLRequest(url: URL(string: baseUrl + url)!)
        request.httpMethod = method
        for (key, value) in headers {
            request.setValue(value, forHTTPHeaderField: key)
        }
        if let body {
            request.httpBody = Data(body.utf8)
        }
        let (data, response) = try await URLSession.shared.data(for: request)
        let http = response as? HTTPURLResponse
        var lowered: [String: String] = [:]
        if let http {
            for (key, value) in http.allHeaderFields {
                if let name = key as? String, let content = value as? String {
                    lowered[name.lowercased()] = content
                }
            }
        }
        let parsed = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        return TransportResponse(status: http?.statusCode ?? 0, headers: lowered, body: parsed)
    }
}

/// The LenGeas platform REST client.
public final class LenGeasClient: Sendable {
    private let transport: any Transport
    private let tokenProvider: any TokenProvider
    private let telemetry: any TelemetryHooks
    private let delayer: @Sendable (Int) async -> Void
    private let sdkVersion: String
    private let negotiated = AtomicNegotiation()

    public init(
        transport: any Transport,
        tokenProvider: any TokenProvider,
        sdkVersion: String = "0.1.0",
        telemetry: any TelemetryHooks = NoTelemetry(),
        delayer: (@Sendable (Int) async -> Void)? = nil
    ) {
        self.transport = transport
        self.tokenProvider = tokenProvider
        self.sdkVersion = sdkVersion
        self.telemetry = telemetry
        self.delayer = delayer ?? { _ in }
    }

    private func requestOnce(
        _ method: String,
        _ path: String,
        extraHeaders: [String: String] = [:],
        body: String? = nil
    ) async throws -> TransportResponse {
        var headers: [String: String] = extraHeaders
        headers[LenGeasCatalog.authHeader] = "\(LenGeasCatalog.authScheme) \(try await tokenProvider.token())"
        headers[LenGeasCatalog.sdkVersionHeader] = sdkVersion
        headers[LenGeasCatalog.versionHeader] = LenGeasCatalog.apiVersion
        telemetry.onRequest(method: method, path: path)
        let started = Date()
        let response = try await transport.request(method, path, headers, body)
        telemetry.onResponse(
            method: method,
            path: path,
            status: response.status,
            elapsedMs: Int(Date().timeIntervalSince(started) * 1000)
        )
        return response
    }

    private func request(
        _ method: String,
        _ path: String,
        extraHeaders: [String: String] = [:],
        body: String? = nil
    ) async throws -> TransportResponse {
        try await ensureNegotiated()
        var attempt = 1
        while true {
            let response = try await requestOnce(method, path, extraHeaders: extraHeaders, body: body)
            if response.status < 400 {
                return response
            }
            let record = response.body["error"] as? [String: Any]
            let code = record?["code"] as? String
            if response.status == 401 && attempt == 1 {
                attempt += 1
                continue
            }
            let retryAfterMs = response.headers["retry-after"]
                .flatMap { Int($0) }
                .map { $0 * 1000 }
            let decision = Retry.classify(
                attempt: attempt,
                httpStatus: response.status,
                code: code,
                retryAfterMs: retryAfterMs
            )
            if !decision.retryable {
                let error = ErrorParser.parse(response.body, fallbackStatus: response.status)
                telemetry.onError(code: error.code, message: error.message)
                throw error
            }
            telemetry.onRetry(attempt: decision.attempt, delayMs: decision.delayMs, reason: decision.reason)
            await delayer(decision.delayMs)
            attempt += 1
        }
    }

    private func ensureNegotiated() async throws {
        if negotiated.value {
            return
        }
        let response = try await requestOnce("GET", "\(LenGeasCatalog.basePath)/version")
        try validateServerVersion(response.body, response.status)
        negotiated.value = true
    }

    private func validateServerVersion(_ body: [String: Any], _ status: Int) throws {
        let serverVersion = body["api_version"] as? String ?? ""
        let major = Int(serverVersion.split(separator: ".").first ?? "") ?? -1
        if status != 200 || major != LenGeasCatalog.compatibility.major {
            throw ApiError(
                code: "version_not_supported",
                message: "Server major version is not supported.",
                httpStatus: status,
                retryable: false
            )
        }
    }

    public func negotiateVersion() async throws -> [String: Any] {
        if negotiated.value {
            return ["api_version": LenGeasCatalog.apiVersion]
        }
        let response = try await requestOnce("GET", "\(LenGeasCatalog.basePath)/version")
        try validateServerVersion(response.body, response.status)
        negotiated.value = true
        return response.body
    }

    public func readState(gameId: String, playerId: String, ifMatch: String? = nil) async throws -> ([String: Any], String) {
        let path = LenGeasCatalog.paths["read_state"]!.template
            .replacingOccurrences(of: "{game_id}", with: gameId)
            .replacingOccurrences(of: "{player_id}", with: playerId)
        var headers: [String: String] = [:]
        if let ifMatch {
            headers[LenGeasCatalog.ifMatchHeader] = ifMatch
        }
        let response = try await request("GET", path, extraHeaders: headers)
        let etag = response.headers["etag"] ?? response.headers[LenGeasCatalog.etagHeader] ?? ""
        return (response.body, etag)
    }

    public func executeAction(
        gameId: String,
        playerId: String,
        actionId: String,
        payload: [String: Any],
        idempotencyKey: String,
        gameProfileId: String,
        expectedStateVersion: Int = 0
    ) async throws -> [String: Any] {
        precondition(!idempotencyKey.isEmpty, "idempotency_key_required")
        let path = LenGeasCatalog.paths["execute_action"]!.template
            .replacingOccurrences(of: "{game_id}", with: gameId)
            .replacingOccurrences(of: "{player_id}", with: playerId)
            .replacingOccurrences(of: "{action_id}", with: actionId)
        let body = canonicalJson([
            "expected_state_version": expectedStateVersion,
            "game_profile_id": gameProfileId,
            "payload": payload,
        ])
        let response = try await request(
            "POST",
            path,
            extraHeaders: [LenGeasCatalog.idempotencyHeader: idempotencyKey],
            body: body
        )
        return response.body
    }

    public func readReceipt(gameId: String, playerId: String, receiptId: String) async throws -> [String: Any] {
        let path = LenGeasCatalog.paths["read_receipt"]!.template
            .replacingOccurrences(of: "{game_id}", with: gameId)
            .replacingOccurrences(of: "{player_id}", with: playerId)
            .replacingOccurrences(of: "{receipt_id}", with: receiptId)
        return try await request("GET", path).body
    }

    public func pollOperation(
        gameId: String,
        playerId: String,
        operationId: String,
        maxPolls: Int = 10
    ) async throws -> [String: Any] {
        let path = LenGeasCatalog.paths["read_operation"]!.template
            .replacingOccurrences(of: "{game_id}", with: gameId)
            .replacingOccurrences(of: "{player_id}", with: playerId)
            .replacingOccurrences(of: "{operation_id}", with: operationId)
        let terminal = Set(LenGeasCatalog.operationStatuses.filter { $0 != "queued" && $0 != "running" })
        for _ in 0..<maxPolls {
            let response = try await request("GET", path)
            if response.status == 200, let status = response.body["status"] as? String, terminal.contains(status) {
                return response.body
            }
            await delayer(1)
        }
        throw ApiError(
            code: "operation_polling_timeout",
            message: "The operation did not finish.",
            httpStatus: 504,
            retryable: false
        )
    }

    public func listAllItems(gameId: String, playerId: String) async throws -> [[String: Any]] {
        let base = LenGeasCatalog.paths["list_items"]!.template
            .replacingOccurrences(of: "{game_id}", with: gameId)
            .replacingOccurrences(of: "{player_id}", with: playerId)
        var collected: [[String: Any]] = []
        var cursor: Cursor?
        while true {
            let path = cursor == nil
                ? base
                : "\(base)?\(LenGeasCatalog.cursorParameter)=\(cursor!.value)"
            let response = try await request("GET", path)
            let page = Pagination.readPage(response.body)
            collected.append(contentsOf: page.items)
            cursor = page.nextCursor
            if cursor == nil {
                return collected
            }
        }
    }
}

/// Small thread-safe negotiation flag.
final class AtomicNegotiation: @unchecked Sendable {
    private var flag = false
    private let lock = NSLock()

    var value: Bool {
        get {
            lock.lock()
            defer { lock.unlock() }
            return flag
        }
        set {
            lock.lock()
            defer { lock.unlock() }
            flag = newValue
        }
    }
}
