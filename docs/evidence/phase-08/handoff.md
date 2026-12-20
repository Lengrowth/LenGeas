# Phase 08 handoff

## Review status

Phase 08 is `in_review`. No owner acceptance is recorded. The full
Phase 08 battery (108 tests across unit, contract, integration, e2e,
and security publishing suites) passed locally, lint and strict type
checks passed, and the prior-phase evidence manifests were refreshed
for the shared-tooling and directory digests. The hosted qualification
passed in
[GitHub Actions run 50648114175](https://github.com/Lengrowth/LenGeas/actions/runs/50648114175)
on commit `7776ffed4b4bf371bbb12ac320b0f84fe6f09f00`, covering the
Phase 08 suites, the full regression battery with the dependency stack,
and the Phase 08 evidence and gate. Mongo, broker, ClamAV, and
object-store credentials are not available locally; see `blockers.md`.
Phases 06 and 07 acceptance also remain outstanding and must not be
assumed.

## What is operational

- `packages/domain/registry.py`: definition registry (drafts, immutable
  versions, channels, ancestry) and module registry (signed releases,
  exact resolution, revocation).
- `packages/domain/publishing.py`: the eleven-stage pipeline engine with
  content-addressed resume, soak, human approval, atomic channel
  publication, canary expansion with automatic rollback, and audit
  reconstruction.
- `packages/domain/definition_migration.py`: session pinning and
  between-session migration with compatibility guards.
- `packages/domain/remote_config.py`, `packages/domain/liveops.py`,
  `packages/domain/assets.py`, `packages/domain/localization.py`.
- `packages/persistence/r2/artifacts.py`: in-memory, filesystem, and
  SigV4-signed R2 content-addressed stores.
- `apps/api/app/registry_api.py` and `apps/api/app/liveops_api.py`:
  injectable authenticated routers for every state machine and API
  command in `docs/reference/registry-publishing-liveops-v1.md`.
- `apps/workers/publishing_workflow.py` and
  `apps/workers/asset_worker/scan.py`: Celery tasks for pipeline
  advancement and asset scanning.

## Public interfaces and versions

- Definition versions: immutable, monotonic per game, identified by
  bundle digest, schema digest, engine range, exact module locks, and
  localization digests.
- Publishing operations: one durable resource per release with eleven
  content-addressed stages, signed release report, and audit events
  (`publishing.*.v1`, `registry.*.v1`, `remote.override_*.v1`,
  `liveops.*.v1`, `asset.*.v1`, `localization.*.v1`,
  `definition.pinned.v1`, `definition.player_migrated.*.v1`).
- Channels: `testing`, `staging`, `production` pointers to published
  versions only.

## Migrations and rollback boundary

No database migration was applied; Phase 08 introduces no new player
data. Rollback moves channel pointers only; forward repair uses a new
definition version plus between-session migration. See
`docs/runbooks/definition-rollback.md`.

## Dashboards, alerts, and runbooks

Stage failures (`publishing.stage_failed.v1`), canary rollbacks
(`publishing.canary_rolled_back.v1`), module revocations
(`registry.module_revoked.v1`), and LiveOps kills
(`liveops.killed.v1`) are the operational alert set. Runbooks:
`definition-publish.md`, `definition-rollback.md`,
`bad-definition.md`, `module-revocation.md`,
`liveops-kill-switch.md`.

## Known medium/low risks (owner: repository owner)

1. Mongo registry transaction/index behavior rests on structural review
   only (no local Docker/Mongo).
2. ClamAV, R2 event notifications, and Cloudflare Images are external;
   adapters are implemented and fixture-tested.
3. Broker delivery for the Celery tasks was not exercised locally.
4. Production composition wiring is not yet exercised end to end.
5. The pipeline's test/migrate/simulate hooks await the real conformance,
   migration, and simulation suites in composition.

## Credentials or external setup the next phase needs

Secret names only: `MONGODB_URI`, `MONGODB_DATABASE`,
`CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `R2_ACCOUNT_ID`,
`R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`,
`CLAMAV_SOCKET_PATH`, plus the Phase 03 identity secrets.

## Exact first command for Phase 09

`task generate`

## Prohibited assumptions

Do not assume Phase 06, 07, or 08 acceptance, live registry publication,
broker operation, ClamAV availability, or any first-party game content.
The pipeline's stage hooks are adapters; do not treat fixture hooks as
the real conformance, migration, or simulation suites.
