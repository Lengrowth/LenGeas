# LiveOps kill switch runbook

## Scope

Stop a live event, season, offer, quest schedule, or content activation
immediately, and kill a remote configuration override.

## Kill a LiveOps object

1. Call the LiveOps kill API with a reason. The object is disabled at
   once: it disappears from the active projection and the calendar state
   becomes `killed`.
2. Kills are idempotent: repeating the call returns the same killed
   object without error.
3. End behavior never re-enables a killed object; closure processing
   skips killed objects.

## Kill a remote override

1. Remote overrides (`packages/domain/remote_config.py`) accept only
   schema-declared `liveops_mutable` fields with bounds; a kill removes
   the override from resolution immediately even inside its window.
2. Overrides expire automatically at their window end; the kill switch is
   for early termination and incidents.
3. Every create, kill, and expiry emits an audit event with the prior and
   current value; reconstruct any past value from
   `remote.override_created.v1` events.

## Prohibited actions

- Never use remote config to touch identity, granted entitlements,
  formula operators, action authority, security rules, ledger semantics,
  item ownership, match result rules, or schema structure; the allowlist
  rejects these fields by code, and any attempt is audited.
- Never edit a LiveOps object in place; create a new versioned object
  with a non-overlapping window or kill the old one first — overlapping
  same-name windows are rejected at creation.
