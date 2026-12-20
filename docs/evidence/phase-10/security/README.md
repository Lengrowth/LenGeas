# Phase 10 security evidence

The Phase 10 security suites cover: outbox events always carry full
tenant scope and partition keys never leak beyond declared identifiers;
delivered and dead-lettered records cannot be resurrected; stale lease
tokens cannot hijack records; forged event envelopes fail the public
JSON Schema; publishers never cross environment topics. Consumers are
isolated by consumer-group identity. Celery tasks fail closed without
composition, names and queues are allowlisted, and idempotency keys are
required for value-sensitive tasks. Analytics rejects forbidden PII at
any payload depth before dedupe, client events cannot claim
server-only events, pseudonyms are environment-scoped, and rows, keys,
and Parquet bytes never carry identifiers or secrets. Governed queries
enforce studio scope with 403s, metric invisibility across studios,
privacy-threshold suppression, and fail-closed authentication.
Notifications enforce cross-player inbox isolation, marketing consent
(422 without recorded consent), opt-out suppression with audited
critical overrides, markup escaping in templates, required
idempotency keys, encrypted token storage, and quiet hours that cannot
be bypassed by resending.

Observed local result: `task test:security -- phase10` passed 14 tests
and the security-relevant unit and integration suites passed with
them. No unresolved high-severity defect was found in the exercised
local cases. Live MSK/RabbitMQ/Valkey/Resend/SNS/VAPID operation,
Cloudflare Pipelines, and R2 SQL were not available locally; see
blockers. This report does not claim those checks passed.
