# Registry, publishing, and LiveOps API v1

Phase 08 exposes two injectable authenticated router factories:
`apps/api/app/registry_api.py` (definitions, modules, publishing,
migrations, remote config) and `apps/api/app/liveops_api.py` (LiveOps,
assets, localization). Production composition must supply the Phase 03
trusted identity provider and durable services; request fields never
select the studio scope.

## Definitions

- `POST /api/v1/studios/{studio_id}/games/{game_id}/definitions/drafts`
  — create a draft; `PATCH .../drafts/{draft_id}` patches an unfrozen
  draft; `POST .../drafts/{draft_id}/freeze` locks the draft and derives
  the canonical bundle digest. Frozen drafts reject mutation with 409
  `draft_frozen`.
- `POST .../drafts/{draft_id}/versions` — mint the next immutable
  monotonic version from the frozen digest with the schema digest, engine
  range, exact module locks, and localization digests.
- `POST .../definitions/{version}/transition/{target}` — the only
  transitions are `draft -> testing -> staging -> published` plus
  `-> rejected` before publication and
  `published -> deprecated -> archived`. Published versions are
  immutable; any later transition returns 409
  `definition_version_immutable`.
- `GET .../definitions/{version}` reads one version; `GET
  .../channels/{channel}` reads the channel pointer.

## Publishing

- `POST .../publishing/operations` creates the operation resource with
  channel, version, reason, and an `emergency` flag that bypasses only
  the soak window.
- `POST .../operations/{id}/approve` records the repository owner's
  approval; AI agents and service accounts receive 409
  `approval_not_human`. Approvals expire after the configured window.
- `POST .../operations/{id}/advance` runs the pipeline
  freeze -> validate -> test -> migrate -> simulate -> report -> stage ->
  soak -> approve -> publish -> canary. `POST .../resume` retries a
  failed operation without re-running succeeded content-addressed stages.
- The canary stage expands 1% -> 10% -> 50% -> 100%; a health breach
  automatically re-points the channel to the prior published version.

## Modules

- `POST /api/v1/studios/{studio_id}/modules` publishes a signed release;
  `POST .../modules/{module_id}/revoke` revokes it with a required
  reason. Revoked releases can never be re-published under the same
  version and fail every new publication's `validate` stage.

## Player migrations

- `POST .../players/{player_id}/migrations` migrates one player between
  sessions. Incompatible saves, engines, or downgrade attempts report
  `blocked` with the exact reason instead of migrating.

## Remote configuration

- `POST .../remote-config` creates a bounded override on a
  schema-declared `liveops_mutable` field only; prohibited fields are
  rejected with 422 `field_not_liveops_mutable`. `GET
  .../remote-config?cohort=...` resolves the active override values.

## LiveOps

- `POST .../liveops` creates a versioned event, season, offer, quest
  schedule, or content activation with UTC windows and an end behavior
  (`stop`, `grace_complete`, `extend`, `archive`). Overlapping same-name
  windows are rejected before creation. `POST .../liveops/{id}/kill` is
  the idempotent kill switch. `GET .../liveops/calendar` returns the
  planning calendar with per-object states.

## Assets and localization

- `POST .../assets` requests a quarantine upload with declared type,
  size, SHA-256, and license; `POST .../assets/{id}/upload` delivers the
  bytes; `POST .../scan` runs the scan worker path; `POST .../publish`
  publishes approved assets behind content-addressed URLs; `POST
  .../revoke` removes delivery for takedown or license expiry.
- `POST .../localization/catalogs` adds a validated ICU MessageFormat 2
  catalog; `GET .../localization?locale=...&keys=...` resolves with the
  exact-locale, language, source-locale, then English fallback chain.

## Persistence

`MongoRegistryRepository` uses only the documented
`definition_versions`, `definition_channels`, `module_releases`,
`publishing_operations`, and `outbox_events` collections. R2 bundles use
content-addressed keys `<studio_id>/<game_id>/<artifact_type>/<digest>`
through `packages/persistence/r2/artifacts.py`.
