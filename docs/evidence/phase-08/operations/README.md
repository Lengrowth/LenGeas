# Phase 08 operational evidence

Registry and channel index creation is exposed by
`MongoRegistryRepository.ensure_indexes` for the documented
`definition_versions`, `definition_channels`, `module_releases`,
`publishing_operations`, and `outbox_events` collections; it must run
through the repository migration process before traffic. Publishing
operations persist stage attempts, artifact digests, the signed release
report, approval, and canary state, and failed operations are preserved
for investigation. The Celery tasks `lengeas.publishing.advance`,
`lengeas.publishing.resume`, and `lengeas.assets.scan` are wired on the
`critical` and `default` queues in `apps/workers/`.

Operational response steps are in `docs/runbooks/definition-publish.md`,
`definition-rollback.md`, `bad-definition.md`,
`module-revocation.md`, and `liveops-kill-switch.md`.

The local workstation has no Docker, `MONGODB_URI`,
`CELERY_BROKER_URL`, ClamAV daemon, or object-store credentials.
Consequently the Mongo index/transaction drill, broker delivery, live
scanning, and R2/Images delivery could not run locally; those remain
explicit Phase 08 risks.
