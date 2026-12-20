# Save sync support runbook

## Scope

Operate Phase 09 saves, offline synchronization, migrations, and quarantine:
`packages/domain/{saves,save_migrations,journal,sync,offline_progress,sync_security}.py`
and the routes in `apps/api/app/sync_api.py`.

## Save checkpoints

- Checkpoints are immutable; the current pointer lives in the player
  profile. `SaveError("checkpoint_pointer_conflict")` means two writers
  raced on the same prior checkpoint — the loser retries from the new
  current checkpoint.
- Retention evicts the oldest checkpoints per player; restore names an
  old checkpoint current again and is audit-logged.

## Sync failures

| Code | Meaning | Action |
|---|---|---|
| `state_digest_mismatch` | client snapshot is not the checkpoint state | client must reload and re-journal; never merge snapshots by hand |
| `device_sequence_stale` | device replayed an already-accepted sequence | check duplicate delivery; never force accept |
| `journal_sequence_gap` | missing or out-of-order entries | device must resend the full journal from the accepted sequence |
| `journal_chain_break` | entry prior digest does not chain | treat as tampering; review the device |
| `device_signature_invalid` | journal signature fails | verify the device key; if stolen, quarantine and rotate |
| `definition_mismatch` / `engine_mismatch` | stale definition/engine | migrate the player between sessions, then resync |
| `value_divergence` | server replay digest differs from the client's | disputed value is quarantined, never granted |
| `non_commutative_rebase` | conflicting non-commutative action | client must rebase the journal against the server patch |

## Offline progress

- The platform cap is 30 days; definitions may lower it. Caps never
  exceed the platform cap (`definition_cap_invalid`).
- Clock rollback credits zero and reports the shift as a fraud signal.
- Aggregate/tick equivalence is enforced: `aggregate_tick_mismatch`
  means the definition's declared rounding is inconsistent — fix the
  definition, never hand-adjust the credit.

## Quarantine workflow

1. Every `value_divergence` rejection returns a `quarantine_reference`
   and `support_reference`; disputed value is held, not granted.
2. Review `GET .../saves/quarantine` for the player, inspect the fraud
   signals, and resolve with a recorded reason:
   `POST .../saves/quarantine/{reference}/resolve`.
3. Resolution is terminal and audited; compensation for genuinely
   granted value is a separate economy transaction per
   `docs/runbooks/economy-inventory-support.md`.
4. Never delete quarantine records; they are the investigation and
   audit trail.

## Migration support

- The migration registry validates every supported version's golden
  fixtures (`tools/dev/save_migration_cli.py validate`) and prints the
  every-version matrix (`matrix`).
- A failed migration raises `migration_failed:<version>:<type>`; fix
  the step and re-register — never migrate state by hand.
