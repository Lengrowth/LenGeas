# Definition publish runbook

## Scope

Operate the Phase 08 definition publishing pipeline: drafts, versions,
promotion stages, approvals, channels, and the publishing operations API in
`apps/api/app/registry_api.py`. The domain engine is
`packages/domain/publishing.py`; the durable workflow is the Celery task
`lengeas.publishing.advance` in `apps/workers/publishing_workflow.py`.

## Pipeline stages

`freeze -> validate -> test -> migrate -> simulate -> report -> stage ->
soak -> approve -> publish -> canary`

Every stage is content-addressed: the stage input digest chains the bundle
digest with every prior succeeded stage, so `resume` re-runs only the failed
stage and never repeats successful work. A failed publication preserves the
signed release report, stage list, and failure code for investigation;
never delete a failed operation.

## Normal release

1. Author a draft (`POST .../definitions/drafts`), patch it, then freeze.
   A frozen draft rejects every further mutation; create a new draft for
   the next change.
2. Create the version from the frozen draft, then create the publishing
   operation naming the target channel and a reason.
3. Advance the operation. Stage attempts transition the version through
   `testing` and `staging`. The soak stage enforces the configured staging
   window; only operations created with `emergency: true` bypass it, and
   those still require the approval below.
4. Record the repository owner's approval. AI agents and service accounts
   are rejected (`approval_not_human`); approvals expire after the
   configured window.
5. Advance to `publish`: the version transitions to `published`, the
   channel pointer is updated, and the canary stage expands assignment
   1% -> 10% -> 50% -> 100% while health metrics stay clean. A breach
   re-points the channel to the prior published version automatically and
   fails the operation with `health_breach:*`.

## Alerts

- `publishing.stage_failed.v1` with `soak_window_incomplete` means a normal
  release advanced before the soak window elapsed; wait or use the
  emergency path with an incident record.
- `publishing.approval_recorded.v1` from any `ai_agent` is impossible by
  construction; if one appears in audit, treat it as a security incident.
- `publishing.canary_rolled_back.v1` pages the on-call: inspect the named
  metric before re-attempting the release.

## Rollback boundary

The channel pointer moves to a previously published version only; a
definition version is never mutated after publication. See
`definition-rollback.md` for the rollback drill.
