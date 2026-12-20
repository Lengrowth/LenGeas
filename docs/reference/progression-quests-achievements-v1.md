# Progression, Quests, and Achievements API v1

Phase 07 exposes an injectable authenticated router factory at
`apps/api/app/progression_api.py`. Production composition must supply the
Phase 03 trusted identity provider, published-definition providers, a
server-side requirement evaluator, the active definition digest provider,
and durable repositories; request fields never select the studio scope and
never carry requirement results or definition digests.

## Progression graphs

- `GET /api/v1/games/{game_id}/players/{player_id}/progression?game_profile_id=...&graph_id=...`
  — one graph projection with `graph_id`, `state_version`, and per-node
  `status` (`locked`, `unlocked`, `completed`), `unlocked_at`,
  `times_unlocked`, and `completed_at`.
- `POST /api/v1/games/{game_id}/players/{player_id}/progression/graphs/{graph_id}/nodes/{node_id}/unlock`
  and `.../complete` — action-based transitions; both require
  `Idempotency-Key` and a body with only `game_profile_id`.
- The server evaluates node requirements through the injected evaluator and
  validates dependencies, exclusive groups, and repeat policies
  (`once`, `repeatable`, `cooldown`) inside the domain service. Unlocking one
  node of an exclusive group permanently locks its siblings.
- Graph publication rejects missing references, cycles, unreachable required
  nodes, and contradictory exclusive groups. `ProgressionGraph.build` is the
  only construction path; `topological_order()` is deterministic with the
  node ID as tie-breaker.
- `progression_commands_from_runtime_plan` accepts only trusted runtime
  `unlock` and `complete_objective` effects; direct state writes against
  progression or quest paths are rejected.

## Quests

- `GET .../quests?game_profile_id=...` — instance projection with status,
  pinned `definition_digest`, objective progress, and completed objectives.
- `POST .../quests/{quest_id}/start` — pins the active definition digest at
  start; `POST .../quests/{quest_id}/objectives/{objective_id}/complete`
  marks an objective complete; `POST .../quests/{quest_id}/claim` claims a
  completed quest exactly once and grants rewards through the injected
  Phase 06 economy granter with a derived idempotency key.
- Objectives subscribe to event types or named actions; duplicate event IDs
  never advance a counter twice. Deadlines use logical time; expired quests
  cannot be claimed. Objective writes and claims that arrive under a
  different definition digest than the pinned one fail with
  `quest_definition_pin_conflict`.
- `quest_projection_from_events` rebuilds every instance from the ordered
  `quest.*` event stream.

## Achievements

- `GET .../achievements?game_profile_id=...` — progress projection; locked
  hidden achievements are never disclosed.
- One-time unlock is idempotent per key; repeatable achievements count
  unlocks. Global achievements unlock in a target game only through the
  approved Phase 06 cross-game delivery contract with target action
  `achievement.grant_global`.
- `achievement_backfill` recomputes progress and unlock state from event
  history for newly added achievements.

## Modifiers and unlock registry

- Modifiers are typed (`add`, `multiply`, `set`), scoped (`player`, `game`,
  `graph`, `node`, `quest`, `achievement`), and owned by exactly one
  unlock ID through `UnlockRegistry.build`, which rejects ownership and
  duplicate registration conflicts and per-target policy conflicts.
- Evaluation order is stable by priority (descending) then modifier ID
  (ascending). Stacking policies: `stack` sums every contribution, `max`
  applies the largest single contribution, `replace` applies only the
  highest-priority one. Duration hooks expire on logical time or on a fired
  event type.

## Persistence

- Node progress lives in `player_states` namespace documents
  `progression.{graph_id}`; quest instances in `quests`; achievement
  progress in `achievements`. Receipts, idempotency records, and outbox
  events use the Phase 06 collections. No new collection is introduced.
- `MongoProgressionRepository.ensure_indexes` creates the unique instance
  and progress indexes; it must run before traffic is enabled. See
  `docs/runbooks/progression-support.md` for stuck-quest, definition-pin,
  and cross-game grant support procedures.
