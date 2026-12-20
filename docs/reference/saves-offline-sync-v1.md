# Saves, Offline Sync, and Quarantine API v1

Phase 09 exposes one injectable authenticated router factory at
`apps/api/app/sync_api.py`. Production composition must supply the
Phase 03 trusted identity provider, a durable save repository
(`MongoSaveRepository`), the sync service, the offline evaluator, the
quarantine service, and the migration registry.

## Save checkpoints

- `POST /api/v1/games/{game_id}/players/{player_id}/saves/checkpoints?device_id=...`
  — commits an immutable checkpoint from the canonical envelope (game
  version, definition digest, engine version, save schema version,
  module state versions, state version, state, logical last-active
  time). `prior_checkpoint_id` enforces optimistic pointer transitions;
  conflicts return 409 `checkpoint_pointer_conflict`.
- `GET .../saves/checkpoints/{checkpoint_id}` — reads checkpoint
  identity and digest; state bytes never travel without authorization.

## Sync protocol

- `POST .../saves/sync/preview?device_id=...` — validates the
  checkpoint digest, device sequence, and compressed signed journal,
  replays every entry through the injected action applier, and returns
  the full response envelope without any mutation.
- `POST .../saves/sync/commit?device_id=...` — the same replay plus a
  durable commit keyed by the mandatory `Idempotency-Key`; retries with
  the same key return the identical response.
- The response contains `accepted_sequence`, `checkpoint_id`,
  `state_version`, `state_digest`, `state_patch`, `rejected_actions`
  (stable per-entry codes), `migration_required`,
  `quarantine_reference`, `support_reference`, `server_time`, and
  `status` (`accepted` or `quarantined`).
- Value domains always replay actions; snapshot-winner policies do not
  exist. Non-commutative actions return `non_commutative_rebase` and
  the client rebases.

## Offline progress

- `POST .../saves/offline-progress?device_id=...` — body carries
  `generators` (rate per day), `last_active_at`, `requested_until`, and
  the optional `definition_cap_days`. Returns credited microseconds,
  clock shift, clamp flag, generated totals, and the deterministic
  `receipt_digest`. Aggregate and tick execution are proven equal under
  the declared rounding; a mismatch rejects the definition.

## Quarantine

- `GET .../saves/quarantine` — lists the player's quarantine records
  with signals and support references.
- `POST .../saves/quarantine/{reference}/resolve` — records the
  terminal, audited resolution reason.

## Persistence

`MongoSaveRepository` uses the documented `saves` and `save_migrations`
collections plus the player profile current pointer. Migration golden
fixtures live under `tests/conformance/fixtures/saves/v*/` and are
validated by `tools/dev/save_migration_cli.py`.
