# Bad definition runbook

## Scope

Handle a definition that fails validation, conformance, migration dry-run,
or simulation during the publishing pipeline.

## Failure locations

| Stage | Failure code | Meaning |
|---|---|---|
| freeze | `definition_version_not_found` | the operation names a version that does not exist |
| validate | `module_revoked`, `module_digest_mismatch`, `module_release_not_found` | the version consumes a revoked or tampered module |
| test | injected conformance hook code | the bundle fails conformance actions |
| migrate | injected dry-run code | a supported save version cannot migrate |
| simulate | injected balance code | mandatory balance assertions failed |
| soak | `soak_window_incomplete` | the staging window has not elapsed |
| approve | `approval_missing`, `approval_not_human`, `approval_expired` | no valid owner approval |
| publish | `channel_target_not_published` and registry transitions | state machine violation |
| canary | `health_breach:*` | error, latency, integrity, or economy threshold breach |

## Procedure

1. Read the failed operation: stage attempts, input digests, and the
   failure code identify the exact stage. Failed operations keep the
   signed release report produced before the failure.
2. Fix the draft or module. A frozen draft is never unfrozen; author a
   new draft and a new version.
3. Create a new operation (or `resume` the failed one when the fix is
   external to the content). `resume` re-runs only the failed stage —
   succeeded content-addressed stages are never repeated.
4. Never delete failed operations, reports, or stage records; they are
   the investigation record required by the publishing contract.

## Definition pinning guarantee

Published versions are immutable; a bad definition can never silently
replace live content because the channel only accepts `published` targets
and the publish stage refuses a version outside the state machine.
