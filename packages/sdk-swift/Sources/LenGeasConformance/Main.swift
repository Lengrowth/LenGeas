import Foundation
import LenGeasSdk

final class ScriptedTokenProvider: TokenProvider {
    private let primary: String
    private let refreshed: String
    private let switchAfter: Int
    private var calls = 0
    private let lock = NSLock()

    init(primary: String, refreshed: String, switchAfter: Int) {
        self.primary = primary
        self.refreshed = refreshed
        self.switchAfter = switchAfter
    }

    func token() async throws -> String {
        lock.lock()
        calls += 1
        let current = calls <= switchAfter ? primary : refreshed
        lock.unlock()
        return current
    }
}

func findRoot() -> String {
    var directory = FileManager.default.currentDirectoryPath
    while !FileManager.default.fileExists(atPath: directory + "/pnpm-workspace.yaml") {
        let parent = (directory as NSString).deletingLastPathComponent
        if parent == directory {
            return FileManager.default.currentDirectoryPath
        }
        directory = parent
    }
    return directory
}

@main
enum ConformanceMain {
    static func main() async throws {
        let baseUrl = CommandLine.arguments.count > 1
            ? CommandLine.arguments[1]
            : ProcessInfo.processInfo.environment["CONFORMANCE_BASE_URL"] ?? "http://127.0.0.1:8788"
        let root = findRoot()
        let scenarioPath = root + "/tests/contract/sdk-conformance/scenarios.json"
        let scenarioData = try Data(contentsOf: URL(fileURLWithPath: scenarioPath))
        let scenario = try JSONSerialization.jsonObject(with: scenarioData) as! [String: Any]
        let scenarioId = scenario["scenario_id"] as! String
        let gameId = scenario["game_id"] as! String
        let playerId = scenario["player_id"] as! String
        let profileId = scenario["game_profile_id"] as! String
        let tokens = scenario["tokens"] as! [String: Any]
        let sdkVersion = scenario["sdk_version"] as! String

        let direct = UrlSessionTransport(baseUrl: baseUrl)
        let reportData = try await direct.request("GET", "/__conformance/report", [:], nil)
        let report = reportData.body
        let challengeTokenCall = report["challenge_token_call"] as! Int
        _ = try await direct.request("POST", "/__conformance/reset", [:], nil)

        let client = LenGeasClient(
            transport: UrlSessionTransport(baseUrl: baseUrl),
            tokenProvider: ScriptedTokenProvider(
                primary: tokens["primary"] as! String,
                refreshed: tokens["refreshed"] as! String,
                switchAfter: challengeTokenCall
            ),
            sdkVersion: sdkVersion
        )
        var failures: [String] = []
        let steps = scenario["steps"] as! [[String: Any]]
        for step in steps {
            let operation = step["operation"] as! String
            let stepNumber = step["step"] as! Int
            let key = "conformance-\(scenarioId)-\(stepNumber)"
            do {
                switch operation {
                case "negotiate_version":
                    _ = try await client.negotiateVersion()
                case "read_state":
                    let (_, etag) = try await client.readState(gameId: gameId, playerId: playerId)
                    if etag != "\"state-v3\"" {
                        failures.append("step \(stepNumber): unexpected etag \(etag)")
                    }
                case "read_state_stale_if_match":
                    try await expectError("state_conflict", failures, stepNumber) {
                        _ = try await client.readState(gameId: gameId, playerId: playerId, ifMatch: "\"stale-v1\"")
                    }
                case "execute_action", "replay_action", "execute_conflict_action", "execute_retryable_action":
                    let actionId = step["action_id"] as! String
                    let payload = (step["payload"] as? [String: Any]) ?? [:]
                    if let expectedError = step["expected_error_code"] as? String {
                        try await expectError(expectedError, failures, stepNumber) {
                            _ = try await client.executeAction(
                                gameId: gameId,
                                playerId: playerId,
                                actionId: actionId,
                                payload: payload,
                                idempotencyKey: key,
                                gameProfileId: profileId
                            )
                        }
                    } else {
                        let receipt = try await client.executeAction(
                            gameId: gameId,
                            playerId: playerId,
                            actionId: actionId,
                            payload: payload,
                            idempotencyKey: key,
                            gameProfileId: profileId
                        )
                        let expected = (step["expected_receipt_status"] as? String) ?? "committed"
                        if (receipt["status"] as? String) != expected {
                            failures.append("step \(stepNumber): receipt status mismatch")
                        }
                    }
                case "paginate_items":
                    let items = try await client.listAllItems(gameId: gameId, playerId: playerId)
                    let ids = items.compactMap { $0["item_id"] as? String }
                    if ids != ["fixture_item_a", "fixture_item_b", "fixture_item_c"] {
                        failures.append("step \(stepNumber): pagination mismatch")
                    }
                case "poll_operation":
                    let result = try await client.pollOperation(
                        gameId: gameId,
                        playerId: playerId,
                        operationId: "fixture-operation"
                    )
                    let terminal = step["expected_terminal_status"] as! String
                    if (result["status"] as? String) != terminal {
                        failures.append("step \(stepNumber): operation status mismatch")
                    }
                case "token_refresh_read_state":
                    let (state, _) = try await client.readState(gameId: gameId, playerId: playerId)
                    let expectedVersion = step["expected_state_version"] as! Int
                    if (state["state_version"] as? Int) != expectedVersion {
                        failures.append("step \(stepNumber): state version mismatch")
                    }
                case "read_missing_receipt":
                    try await expectError("resource_not_found", failures, stepNumber) {
                        _ = try await client.readReceipt(
                            gameId: gameId,
                            playerId: playerId,
                            receiptId: "fixture-missing-receipt"
                        )
                    }
                default:
                    failures.append("step \(stepNumber): unknown operation \(operation)")
                }
            } catch let error as ApiError {
                failures.append("step \(stepNumber): unexpected ApiError \(error.code)")
            }
        }

        let finalResponse = try await direct.request("GET", "/__conformance/report", [:], nil)
        let final = finalResponse.body
        let observed = final["observed"] as! [[String: Any]]
        let expected = final["expected"] as! [[String: Any]]
        var mismatches: [Int] = []
        for index in 0..<max(observed.count, expected.count) {
            let got = index < observed.count ? canonicalJson(observed[index]) : "null"
            let want = index < expected.count ? canonicalJson(expected[index]) : "null"
            if got != want {
                mismatches.append(index)
            }
        }
        let status = mismatches.isEmpty && failures.isEmpty ? "pass" : "fail"
        let payload: [String: Any] = [
            "language": "swift",
            "scenario_id": scenarioId,
            "status": status,
            "observed_requests": observed.count,
            "expected_requests": expected.count,
            "mismatches": mismatches,
        ]
        print(canonicalJson(payload))
        if status == "fail" {
            exit(1)
        }
    }

    static func expectError(
        _ code: String,
        _ failures: inout [String],
        _ step: Int,
        _ block: () async throws -> Void
    ) async throws {
        do {
            try await block()
            failures.append("step \(step): expected error \(code) but the call succeeded")
        } catch let error as ApiError {
            if error.code != code {
                failures.append("step \(step): expected error \(code), got \(error.code)")
            }
        }
    }
}
