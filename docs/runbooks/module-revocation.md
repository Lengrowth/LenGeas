# Module revocation runbook

## Scope

Revoke a signed mechanics package release in the internal module registry
(`packages/domain/registry.py`, `InMemoryModuleRegistry` in tests and
`MongoRegistryRepository` in production composition).

## Procedure

1. Record the revocation with a reason through the module API. Revocation
   is idempotent-by-error: a second revocation of the same release fails
   with `module_release_already_revoked`.
2. The registry immediately blocks every new publication that consumes
   the release: the pipeline `validate` stage fails with
   `module_revoked` before any content is staged.
3. Enumerate published definitions that pinned the revoked digest.
   Existing live releases are not force-rolled; the owner records an
   incident decision: roll the channel back to a version without the
   module, or forward-repair with a replacement module and a new
   definition version.
4. Never unpublish or mutate the revoked release record. The signature,
   digest, and revocation reason are the audit evidence.

## Alerts

- `registry.module_revoked.v1` pages on-call: every subsequent
  `publishing.stage_failed.v1` with `module_revoked` belongs to the same
  incident.
- A `module_digest_mismatch` in `validate` indicates a definition pinned
  a different digest than the registry stores; treat as tampering and
  follow the security incident process.
