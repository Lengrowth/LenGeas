# Phase 09 handoff

## Review status

Phase 09 is `in_review`. No owner acceptance is recorded. The full
Phase 09 battery (76 tests across unit, contract, integration, e2e,
and security saves suites) passed locally, lint and strict type checks
passed, migration golden fixtures and the every-version matrix validate,
and the prior-phase evidence manifests were refreshed for the
shared-tooling digests. The hosted qualification passed in
[GitHub Actions run 50673980369](https://github.com/Lengrowth/LenGeas/actions/runs/50673980369)
on commit `bb2e46edd3e7bcf38862eb7f70f266acd2de56ce`, covering the
Phase 09 suites with migration validation and the full regression
battery with the dependency stack. Mongo, broker, and failover
infrastructure are not available locally; see `blockers.md`. Phases 06,
07, and 08 acceptance also remain outstanding and must not be assumed.

## What is operational

- `packages/domain/saves.py`: canonical envelopes, immutable
  checkpoints, current pointers, retention, and restore.
- `packages/domain/save_migrations.py`: pure adjacent-version steps,
  chain resolution, dry-runs, telemetry, and the supported-version
  matrix; `tools/dev/save_migration_cli.py` validates the golden
  fixtures under `tests/conformance/fixtures/saves/v*/`.
- `packages/domain/journal.py`: the signed client journal contract
  (sequences, digest chains, device HMAC signers/verifiers,
  deterministic compression) plus per-device accepted-sequence storage.
- `packages/domain/sync.py`: preview (pure) and idempotent commit
  replay with per-entry rejection codes, migration requirements,
  quarantine/support references, and the full response envelope.
- `packages/domain/offline_progress.py`: aggregate generator
  evaluation with the 30-day cap, definition caps, clock-shift
  detection, receipts, and the aggregate/tick equivalence proof.
- `packages/domain/sync_security.py`: the eight fraud signals,
  quarantine records, and audited terminal resolution.
- `apps/api/app/sync_api.py`: the authenticated checkpoint, sync
  preview/commit, offline-progress, and quarantine routes.
- `packages/persistence/mongodb/saves.py`: durable checkpoint
  repository over the documented collections.

## Public interfaces and versions

- Checkpoint IDs and quarantine/support references are UUIDv7; journal
  entries chain prior/result digests signed with per-device HMAC-SHA256
  over canonical bytes.
- Stable sync error codes: `state_digest_mismatch`,
  `device_sequence_stale`, `journal_sequence_gap`,
  `journal_chain_break`, `device_signature_invalid`,
  `definition_mismatch`, `engine_mismatch`, `value_divergence`,
  `non_commutative_rebase`, `branch_choice_required`,
  `aggregate_tick_mismatch`, `definition_cap_invalid`.
- Offline receipts are deterministic SHA-256 digests over credited time
  and generated totals.

## Migrations and rollback boundary

Checkpoint history is immutable; restore re-points the current pointer
and is audit-logged. No database migration was applied in this phase.

## Dashboards, alerts, and runbooks

Fraud signal recording (`value_divergence`, `clock_rollback`,
`impossible_action_rate`, `device_fan_out`, `invalid_device_signature`,
`definition_mismatch`, `repeated_rejected_journal`, `unknown_seed`)
and quarantine open/resolve events are the operational alert set.
Runbook: `docs/runbooks/save-sync-support.md`.

## Known medium/low risks (owner: repository owner)

1. Mongo checkpoint transaction/index behavior rests on structural
   review only (no local Docker/Mongo).
2. Atlas/Valkey failover drills and the literal 10,000-device scale
   run require hosted infrastructure.
3. Production composition (runtime action applier, device key
   management, timer catch-up) is not yet exercised end to end.
4. Cross-SDK journal byte parity is a later hardening pass on the
   Phase 07 conformance harness.

## Credentials or external setup the next phase needs

Secret names only: `MONGODB_URI`, `MONGODB_DATABASE`,
`CELERY_BROKER_URL`, plus the device-key management service when the
sync router goes live.

## Exact first command for Phase 10

`task generate`

## Prohibited assumptions

Do not assume Phase 06, 07, 08, or 09 acceptance, live database
operation, broker operation, or any first-party game content. Value
conflicts are resolved only by action replay; no snapshot-winner policy
exists and none may be added.
