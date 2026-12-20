# Progression support runbook

## Scope

Operate Phase 07 progression graphs, quests, achievements, modifiers, and
unlock registry. Route value-related grant failures to
`docs/runbooks/economy-inventory-support.md`.

## Alerts and dashboards

- `progression.node_unlocked.v1`, `quest.claimed.v1`, and
  `achievement.unlocked.v1` outbox volume is the live progression-activity
  signal; alert on sustained zero traffic for an active game.
- `idempotency_conflict` on progression routes signals client key reuse for
  different commands; alert on rate above the per-player baseline.
- `quest_definition_pin_conflict` spikes indicate a definition was published
  while pinned quests were in flight; see the pinned-digest procedure.

## Procedures

### Stuck quest objective

1. Read the player quest projection (`GET .../quests?game_profile_id=...`)
   and compare `definition_digest` with the active environment definition
   digest.
2. If digests match and the objective counters stall, inspect the subscribed
   event type delivery for the player partition
   (`game_id:player_id`).
3. Never edit quest documents directly. Re-drive the source event through
   the documented action, or complete the objective through the API with a
   new idempotency key.
4. Record the repair in `audit_logs`; the reconciliation task reports the
   mismatch until the projection is rebuilt from events.

### Pinned-digest conflicts

1. A quest started under definition digest A rejects objective writes and
   claims arriving with digest B by design.
2. To migrate in-flight quests, publish a definition version whose quest IDs
   and objectives are additive; let players finish or expire pinned quests.
3. Never rewrite a quest instance's pinned digest. The projector
   (`quest_projection_from_events`) rebuilds from events, so manual edits
   diverge and reconciliation will quarantine the instance.

### Hidden achievement disclosure reports

1. Hidden achievements are absent from projections until unlocked. If a
   player reports a hidden achievement they cannot see, verify the unlock
   event exists before disclosing anything.
2. Never confirm the existence of a locked hidden achievement in support
   responses.

### Cross-game global grants

1. Global achievement grants only through approved cross-game contracts with
   target action `achievement.grant_global`.
2. A failed grant leaves the source achievement unlocked; the delivery is
   idempotent per source event, so re-drive the event.
3. Revoke the contract to stop future deliveries; historical deliveries
   remain durable receipts.

### Modifier disputes

1. Modifier evaluation is deterministic: order by priority descending, then
   modifier ID ascending; per-target policies never mix.
2. Reproduce any disputed value by replaying the unlock set and duration
   hooks with `evaluate_modifiers`; store the replay in the ticket.
3. Registration conflicts (`modifier_ownership_conflict`,
   `duplicate_modifier_registration`, `modifier_policy_conflict`) are
   definition-time failures; fix the blueprint, never the runtime state.

## Rollback boundary

Progression, quest, and achievement writes are versioned per namespace
document with idempotency receipts and outbox events. Roll back by replaying
the event projectors onto a restored database snapshot; never edit state
documents directly.
