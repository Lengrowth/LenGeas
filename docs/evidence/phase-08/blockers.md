# Phase 08 blockers and open risks

## Implementation blockers

None identified in the local domain, adapter-contract, API-boundary,
pipeline, or gate checks. Phase status remains `in_review`; no owner
acceptance is recorded. Phases 06 and 07 acceptance also remain
outstanding and must not be assumed.

## Unavailable qualification and infrastructure

- **Mongo registry transactions:** Docker and `mongosh` are not installed
  and `MONGODB_URI` is absent, so `MongoRegistryRepository` index and
  transaction behavior was not exercised locally. In-memory adapters
  carried the functional suites.
- **ClamAV and object storage:** the live ClamAV daemon, R2 event
  notifications, quarantine/approved buckets, and Cloudflare Images
  delivery are external services not present on this workstation. The
  scan worker implements the ClamAV INSTREAM protocol and the R2
  adapter implements SigV4 request signing, but local runs used
  fixture scanners and in-process stores.
- **Celery/RabbitMQ:** `CELERY_BROKER_URL` is absent; the publishing and
  asset workers are wired as Celery tasks but were not exercised against
  a live broker locally.
- **Production composition:** the registry, publishing, LiveOps, asset,
  and localization services must be wired to durable Mongo repositories,
  the broker, and the Phase 03 trusted identity provider before any
  traffic; the routers require injected services by design.
- **Live stage hooks:** the test/migrate/simulate pipeline stages are
  injectable adapters in the domain engine; production composition must
  register the real conformance, migration dry-run, and simulation
  suites (Phase 11 deepens simulation).
