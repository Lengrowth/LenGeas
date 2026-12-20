# Definition rollback runbook

## Scope

Move an environment channel back to a previously published definition
version, guard incompatible saves, and forward-repair state.

## Procedure

1. Confirm the target version is `published` in
   `packages/domain/registry.py` terms. Rollback only re-points the
   channel; it never transitions a version out of `published`.
2. Check every affected player pin through
   `packages/domain/definition_migration.py`:
   `check_compatibility` accepts the target only when it is not a
   downgrade for the player's current version, the target save schema is
   at least the player's save schema, and the engine range accepts the
   running engine. A blocked player reports
   `definition_rollback_incompatible`, `save_schema_incompatible`, or
   `engine_range_incompatible` — never migrate them by force.
3. Re-point the channel with a recorded reason. The publish pipeline's
   canary monitor performs this automatically on health breach; a manual
   rollback must record the same audit trail.
4. Granted value is never removed by a rollback. Compensation for any
   value imbalance is a separate audited economy transaction
   (`docs/runbooks/economy-inventory-support.md`).
5. Incompatible state is forward-repaired: publish a new definition with
   the required migration and migrate players between sessions with the
   idempotent migration action.

## Verification

- Every channel pointer change emits `registry.channel_pointed.v1` with
  the previous and new version; confirm the pair in the audit stream.
- Reconstruct the full operation history with
  `reconstruct_from_events` and attach it to the incident record.
