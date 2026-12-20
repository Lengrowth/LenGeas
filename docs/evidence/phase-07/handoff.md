# Phase 07 handoff

## Review status

Phase 07 is `in_review`. No owner acceptance is recorded. The full Phase 07
test battery (81 tests across unit, property, contract, integration, e2e,
security, performance, and SDK-conformance suites) passed locally, lint and
strict type checks passed, the local SDKs passed the byte-level conformance
scenario, and both local packages built and clean-installed. The hosted
five-SDK qualification matrix passed in
[GitHub Actions run 50639782821](https://github.com/Lengrowth/LenGeas/actions/runs/50639782821)
on commit `0f7d0bc566a71cdbdf5a89348e284562dfb4aed3`; per-job conclusions
are in `performance/hosted-qualification.json`. Mongo transactions and
registry credentials are not available locally; see `blockers.md`. Phase 06
acceptance is also still outstanding and must not be assumed.

## What is operational

- `packages/domain/{progression,progression_runtime,quests,achievements,modifiers}/`:
  pure domain services with in-memory adapters, event projectors, and the
  trusted runtime-effect bridge. All 81 phase tests exercise these.
- `apps/api/app/progression_api.py`: authenticated router factory
  (progression projection/unlock/complete, quest start/complete/claim,
  achievement projection) requiring the Phase 03 trusted identity, graph
  and definition providers, a server-side requirement evaluator, the active
  definition digest provider, and optional economy reward granter.
- `packages/persistence/mongodb/progression.py`:
  `MongoProgressionRepository` with `ensure_indexes` for the documented
  collections (`player_states` progression namespaces, `quests`,
  `achievements`, plus Phase 06 receipts/idempotency/outbox).
- Five SDKs under `packages/sdk-{python,typescript,csharp,kotlin,swift}/`
  generated from `packages/schemas/sdk/v1/sdk-catalog.json` via
  `task generate`, with the conformance harness under
  `tests/contract/sdk-conformance/` and the CLI
  `tools/dev/sdk_conformance.py` (`serve`, `run`, `aggregate`).
- Packaging tooling `tools/dev/sdk_release.py` (`build`, `verify-install`).

## Public interfaces and versions

- Catalog `sdk-catalog.json` version `0.1.0`, API version `1.0.0`, SDK
  packages `lengeas_sdk==0.1.0a1` (Python) and
  `@lengeas/sdk-typescript@0.1.0-alpha1`; C# `LenGeas.Sdk 0.1.0-alpha1`;
  Kotlin `dev.lengeas:lengeas-sdk-kotlin:0.1.0-alpha1`; Swift package
  `lengeas-sdk-swift`.
- Domain error codes are the router mapping in `progression_api.py` and the
  SDK catalog error list; event types are `progression.node_*`,
  `quest.*`, `achievement.*` (all `.v1`).
- Modifier ordering contract: priority descending, then modifier ID
  ascending; per-target stacking policy is fixed at registration.

## Migrations and rollback boundary

No schema migration was applied; Phase 07 introduces no new collection.
Rollback boundary is the last Phase 06 state: replay
`projection_from_events`, `quest_projection_from_events`, and
`achievement_backfill` onto a restored snapshot instead of editing state
documents.

## Dashboards, alerts, and runbooks

Progression activity alerting is outbox volume for
`progression.node_unlocked.v1`, `quest.claimed.v1`, and
`achievement.unlocked.v1`; idempotency-conflict rate and
`quest_definition_pin_conflict` spikes are the operational signals.
Procedures: `docs/runbooks/progression-support.md`.

## Known medium/low risks (owner: repository owner)

1. C#, Kotlin, and Swift compile evidence rests on the hosted matrix.
2. Mongo repository behavior is structurally reviewed but not locally
   executed (no Docker/`MONGODB_URI`).
3. Registry publish needs owner credentials; packages are built and
   verified only.
4. Production composition wiring is not yet exercised end to end.
5. Broker-driven quest counters await Phase 10 delivery.

## Credentials or external setup the next phase needs

Secret names only: `MONGODB_URI`, `MONGODB_DATABASE`,
`SUPABASE_JWKS_URL`, `SUPABASE_ISSUER`, `SUPABASE_AUDIENCE`,
`TURNSTILE_SECRET`, plus the registry publish tokens when SDK publishing is
activated (`NPM_REGISTRY_TOKEN`, `PYPI_UPLOAD_TOKEN` style names, chosen at
provisioning time).

## Exact first command for Phase 08

`task generate`

## Prohibited assumptions

Do not assume Phase 06 or Phase 07 acceptance, live registry publication,
Mongo deployment, broker operation, or any first-party game content. The
SDK conformance scenario is the only cross-SDK truth; do not fork it per
language.
