# Experiment integrity runbook

## Scope

Investigate sample-ratio mismatches, late exposures, guardrail stops,
key rotation/rebucketing, and owner decision records.

## Guardrail breach and automatic stop

1. The experiment service evaluates declared guardrails (crash,
   latency, economy, purchase, integrity). A breach emits
   `experiment.guardrail_breached.v1` and automatically stops the
   experiment with `stop_reason=guardrail_breach:<metric>`.
2. Inspect the guardrail finding, affected variant metrics, and the
   experiment analysis report. Do not resume a stopped experiment in
   place; create a new versioned experiment with a non-overlapping
   window after the cause is fixed.
3. Only the repository owner (account actor) records a decision
   (`ship`, `iterate`, `stop`, `no_change`, or `rollback`); AI agents and
   service accounts receive `experiment_decision_requires_owner`.

## Sample-ratio mismatch and late exposure

1. Analysis marks `valid=false` and records `sample_ratio.mismatch` or
   `late_exposures` when exposure quality fails. Data-quality failures
   from the daily battery also mark experiment results invalid.
2. Treat invalid results as non-decision evidence. Verify assignment
   persistence (`experiment_assignments`), exposure timing
   (`experiment_exposures`), eligibility snapshots, and analytics
   `experiment_exposed` counts.
3. Late exposures are recorded with `late=true` and excluded from
   variant counts; investigate why the client observed a variant after
   the experiment end or exposure window.

## Key rotation and rebucketing

1. Secrets are stored by version (`SecretStore`). Rotation adds a new
   version; existing assignments keep their stored version.
2. `rebucket` recomputes only unexposed assignments under the new
   version. Exposed players stay locked to one variant for the life of
   the experiment.
3. Never rewrite an exposure or assignment document; preserve the
   audit events `experiment.assigned.v1` and `experiment.exposed.v1`.

## Mutual exclusion

Experiments in the same studio/game/layer cannot overlap while active.
Assignment checks active same-layer experiments and returns no
assignment on conflict instead of placing a player in two variants.
