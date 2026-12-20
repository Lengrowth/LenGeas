import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";

import { FetchTransport, LenGeasClient } from "../../../../packages/sdk-typescript/src/client.ts";
import type { TokenProvider } from "../../../../packages/sdk-typescript/src/tokens.ts";

interface Scenario {
  scenario_id: string;
  api_version: string;
  sdk_version: string;
  game_id: string;
  player_id: string;
  game_profile_id: string;
  tokens: { primary: string; refreshed: string };
  steps: Array<Record<string, unknown> & { step: number; operation: string }>;
}

class ScriptedTokenProvider implements TokenProvider {
  private calls = 0;
  private readonly primary: string;
  private readonly refreshed: string;
  private readonly switchAfter: number;

  constructor(primary: string, refreshed: string, switchAfter: number) {
    this.primary = primary;
    this.refreshed = refreshed;
    this.switchAfter = switchAfter;
  }

  token(): Promise<string> {
    this.calls += 1;
    return Promise.resolve(this.calls <= this.switchAfter ? this.primary : this.refreshed);
  }
}

const baseUrl = process.argv[2] ?? "http://127.0.0.1:8788";
const scenarioPath = resolve("tests/contract/sdk-conformance/scenarios.json");
const scenario: Scenario = JSON.parse(await readFile(scenarioPath, "utf8"));

const reportBefore = await (await fetch(`${baseUrl}/__conformance/report`)).json() as {
  challenge_token_call: number;
};
await fetch(`${baseUrl}/__conformance/reset`, { method: "POST" });

const noDelay = (): Promise<void> => Promise.resolve();
const client = new LenGeasClient(
  new FetchTransport(baseUrl),
  new ScriptedTokenProvider(
    scenario.tokens.primary,
    scenario.tokens.refreshed,
    reportBefore.challenge_token_call,
  ),
  { sdkVersion: scenario.sdk_version, delayer: noDelay },
);

const gameId = scenario.game_id;
const playerId = scenario.player_id;
const profileId = scenario.game_profile_id;
const idempotencyPrefix = `conformance-${scenario.scenario_id}`;

for (const step of scenario.steps) {
  const operation = step.operation;
  if (operation === "negotiate_version") {
    await client.negotiateVersion();
  } else if (operation === "read_state") {
    const result = await client.readState(gameId, playerId);
    assert.equal(result.etag, '"state-v3"');
  } else if (operation === "read_state_stale_if_match") {
    await assert.rejects(client.readState(gameId, playerId, { ifMatch: '"stale-v1"' }), /state_conflict/);
  } else if (
    operation === "execute_action" ||
    operation === "replay_action" ||
    operation === "execute_conflict_action" ||
    operation === "execute_retryable_action"
  ) {
    const actionId = String(step.action_id ?? "");
    const payload = (step.payload ?? {}) as Record<string, unknown>;
    const key = `${idempotencyPrefix}-${step.step}`;
    try {
      const receipt = await client.executeAction(gameId, playerId, actionId, payload, {
        idempotencyKey: key,
        gameProfileId: profileId,
      });
      assert.equal(receipt.status, String(step.expected_receipt_status ?? "committed"));
    } catch (error) {
      assert.ok(
        String(step.expected_error_code ?? "") !== "" ||
          operation === "execute_conflict_action",
        `unexpected failure at step ${step.step}`,
      );
      assert.match(String(error), new RegExp(String(step.expected_error_code ?? "state_conflict")));
    }
  } else if (operation === "paginate_items") {
    const items = await client.listAllItems(gameId, playerId);
    assert.deepEqual(
      items.map((item) => item.item_id),
      ["fixture_item_a", "fixture_item_b", "fixture_item_c"],
    );
  } else if (operation === "poll_operation") {
    const result = await client.pollOperation(gameId, playerId, "fixture-operation");
    assert.equal(result.status, String(step.expected_terminal_status));
  } else if (operation === "token_refresh_read_state") {
    const state = await client.readState(gameId, playerId);
    assert.equal(state.body.state_version, step.expected_state_version);
  } else if (operation === "read_missing_receipt") {
    await assert.rejects(client.readReceipt(gameId, playerId, "fixture-missing-receipt"), /resource_not_found/);
  } else {
    throw new Error(`unknown scenario operation: ${operation}`);
  }
}

const final = (await (await fetch(`${baseUrl}/__conformance/report`)).json()) as {
  observed: Array<Record<string, unknown>>;
  expected: Array<Record<string, unknown>>;
};

const mismatches: Array<Record<string, unknown>> = [];
const count = Math.max(final.observed.length, final.expected.length);
for (let index = 0; index < count; index += 1) {
  const got = final.observed[index] ?? null;
  const want = final.expected[index] ?? null;
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    mismatches.push({ index, observed: got, expected: want });
  }
}

console.log(
  JSON.stringify(
    {
      language: "typescript",
      scenario_id: scenario.scenario_id,
      status: mismatches.length === 0 ? "pass" : "fail",
      observed_requests: final.observed.length,
      expected_requests: final.expected.length,
      mismatches,
    },
  ),
);
if (mismatches.length > 0) {
  process.exit(1);
}
