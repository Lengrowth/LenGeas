# Msk

Private IAM-authenticated TLS MSK Serverless event stream contract.

This module is disabled by default. It is composed by every environment root
without copied resource blocks. Persistent resources must be adopted/imported
when they already exist and must not be created from a console-only procedure.
Secrets are referenced by ARN/name only; values are never variables or state.

## Phase 10 topic and IAM contract

- Topics are named `lengeas.<environment>.<domain>.v1`; dead-letter streams
  are `lengeas.<environment>.<domain>.dlq.v1`.
- The domain list and per-domain retention mirror the checked-in event
  catalog at `packages/schemas/events/catalog.yaml`; the catalog digest is
  pinned through `catalog_digest` so topics cannot drift from the catalog.
- Player events partition by `game_id:player_id`; match events partition by
  `match_id`.
- Producer IAM may only connect, write, and describe the environment's own
  cluster; consumer IAM may only connect, read, describe topics, and manage
  its own consumer group offsets.
- Consumer lag is alarmed from the exported consumer-offset metric per the
  `lag_alarm_contract` output; the runbook is `docs/runbooks/kafka-lag.md`.

## Required controls

- owner, environment, service, cost-center, and data-class tags;
- private-by-default networking and encryption at rest;
- least-privilege identities and actionable alarms;
- an evidence record under `docs/evidence/phase-02/tasks/` before enablement.

## Example

See `examples/complete`.

