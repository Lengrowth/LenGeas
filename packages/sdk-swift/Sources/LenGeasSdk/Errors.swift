import Foundation

/// A LenGeas API error envelope with a stable code and retry flag.
public struct ApiError: Error, CustomStringConvertible {
    public let code: String
    public let message: String
    public let httpStatus: Int
    public let retryable: Bool
    public let requestId: String

    public var description: String { "\(code): \(message)" }

    public init(
        code: String,
        message: String,
        httpStatus: Int,
        retryable: Bool,
        requestId: String = ""
    ) {
        self.code = code
        self.message = message
        self.httpStatus = httpStatus
        self.retryable = retryable
        self.requestId = requestId
    }
}

public enum ErrorParser {
    public static func parse(_ body: [String: Any], fallbackStatus: Int) -> ApiError {
        guard let envelope = body["error"] as? [String: Any] else {
            return ApiError(
                code: "unknown_error",
                message: "The server returned an unstructured error.",
                httpStatus: fallbackStatus,
                retryable: false
            )
        }
        let code = envelope["code"] as? String ?? "unknown_error"
        let message = envelope["message"] as? String ?? ""
        let requestId = envelope["request_id"] as? String ?? ""
        let known = LenGeasCatalog.errorCodes[code]
        return ApiError(
            code: code,
            message: message,
            httpStatus: known?.httpStatus ?? fallbackStatus,
            retryable: known?.retryable ?? false,
            requestId: requestId
        )
    }
}
