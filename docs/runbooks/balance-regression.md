# Balance regression and release gate runbook

## Scope

Investigate simulation digest mismatches, budget failures, balance
assertion blocks, seeded defect corpus failures, and blocked releases.

## Simulation reproducibility failure

1. Confirm the specification digest and seed set are unchanged. Repeated
   specifications must return the stored content-addressed result unless
   `force_recompute` is explicitly authorized.
2. Compare the result manifest, artifact digests, and environment
   metadata. A mismatch blocks the release gate with
   `simulation_digests_mismatch`.
3. Never alter a stored specification, seed, or profile to hide a
   mismatch; create a new pinned specification and investigate the
   engine/definition digest change.

## Budget exceeded

`simulation_budget_exceeded` fails closed and does not cache a result.
Inspect runtime CPU/memory/wall/cost against the pinned budget, reduce
cohort size or duration in a new specification, or obtain an explicit
budget change through the owner process.

## Balance assertion blocks

1. Blocking assertion failures block publication
   (`balance_assertion_blocked`). Warnings block until an approval
   comment is recorded (`balance_warning_unapproved`); approved warnings
   appear in the release report as `balance_warning_approved`.
2. Inspect observed value, cohort, percentile, sample size, confidence
   interval, and baseline effect size. Fix the definition/economy and
   rerun a new specification; do not weaken assertions to obtain a pass.
3. The seeded corpus (`tools/dev/phase11_corpus.py`) must catch all
   required defects; verify the signed report with `verify`.

## Release gate

The publishing `report` stage embeds the full release-gate report in the
signed release report. A blocked release fails at `report` with
`release_gate_blocked:<code>`, preserves the report, and leaves the
channel pointer unchanged. Resume the operation only after the evidence
provider supplies passing simulation, balance, experiment compatibility,
monetization safety, data-quality, and cost evidence.
