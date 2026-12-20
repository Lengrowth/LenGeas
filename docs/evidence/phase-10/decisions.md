# Phase 10 implementation decisions

- Phase 10 proceeds from the fully implemented, hosted-qualified Phase 09
  state while Phase 09 (and 06-08) remain `in_review`. No owner acceptance
  is assumed or recorded for any prior phase; the entry-gate caveat is
  documented in `blockers.md` instead of blocking the implementation work
  the orchestrator assigned.
- The event catalog is checked in at `packages/schemas/events/catalog.yaml`
  and is the single authority for topic routing, partition keys, retention,
  PII class, analytics mapping, owners, dashboards, and replay procedures.
  Every consumer and the analytics ingestion validate events against it;
  the catalog digest is recorded in the Phase 10 manifest.
- MSK topics are named `lengeas.<environment>.<domain>.v1`. Player events
  partition by `game_id:player_id` and match events by `match_id`; no other
  partition key classes exist, so an event without both ids has no order
  guarantee and the publisher rejects events with no partition key.
- The outbox publisher is at-least-once with producer idempotence: the
  broker assigns a per-(producer, partition key) sequence and refuses
  duplicates, the publisher leases records before publishing, and marking
  delivered is a separate terminal transition. A crash between publish and
  the delivered mark replays the same broker sequence and is deduplicated
  at the broker; a crash before publish simply re-leases.
- Dead-lettering is a terminal outbox transition with a reason, never a
  silent drop; the daily stall job re-alerts on records that stay pending
  or retrying beyond the stall window.
- The timer firing key is `<timer_id>:<scheduled_due_at>` and is the
  idempotency boundary for firing: repeated delivery of one fire task can
  never fire the associated action twice.
- Recurring timers compute the next due time from the scheduled due time,
  not from worker completion time; catch-up is bounded by the definition's
  maximum elapsed window and maximum firings and aggregates the overflow
  into one action when the handler supports aggregation.
- Analytics partitions are `environment/game_id/date/hour/event_type/
  schema_major`; Parquet bytes are produced by pinned pyarrow with a fixed
  schema, sorted rows, and deterministic options so identical inputs
  produce identical partition bytes on the pinned version.
- Client events are untrusted and marked as such in the partition metadata;
  server-authored business events are the authority for economy and
  purchase analysis, and the ledger reconciliation compares analytics
  totals against the ledger, never the reverse.
- Data-quality failures mark affected dashboards and experiment results
  invalid; they never delete data or silently repair partitions.
- Notifications never carry economy rewards directly; an inbox message
  references a separate idempotent reward action, and claiming twice is a
  no-op with the same receipt.
- The Terraform credential policy is value-aware as of this phase:
  credential-named assignments must reference a managed secret resource
  (`cloudflare_*`, `aws_*`, `data.*`). The Cloudflare Pipelines sink
  requires a `token` config attribute; the provider-shaped reference to
  `cloudflare_account_token` carries no value in config or state.
  Literal and `var.`/`local.` assignments still fail the gate (probed:
  literal fails, variable fails, reference passes). The same
  value-aware rule was applied to the Phase 02 negative-control
  secret-like check after the first hosted verify run flagged the
  provider-required sink wiring; literals, `var.`, and `local.`
  assignments were probed to still fail both gates.


