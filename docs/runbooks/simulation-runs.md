# Simulation runs runbook

## Scope

Operate headless simulation runs, resume interrupted Spot shards, recover
artifact manifests, and investigate failed balance assertions.

## Detection

- Alert on `lengeas_simulation_queue_depth`, `lengeas_simulation_run_failures`,
  and `lengeas_simulation_budget_exceeded`.
- The simulation dashboard lists active runs, completed sample counts, R2
  artifact digests, wall/CPU/cost usage, and assertion outcomes.
- Runs are addressed by `spec_digest`; repeated specifications return the
  stored result unless `force_recompute` is authorized.

## Resume after Spot termination

1. Read the run manifest by `spec_digest` and note `completed_samples` and
   `total_samples`.
2. The checkpoint collection `simulation_checkpoints` holds completed sample
   keys and outcomes. Re-dispatch `lengeas.simulation.run_shard` or
   `lengeas.simulation.start`; completed samples are skipped and never
   duplicated.
3. Verify the resumed result digest matches a fresh uninterrupted run for the
   same specification and seed set.
4. If artifacts are missing, `lengeas.simulation.aggregate` rewrites the
   content-addressed R2 objects from the checkpoint without re-simulating
   samples.

## Budget or assertion failure

1. Inspect `runtime` in the result manifest; budget breaches fail closed with
   `simulation_budget_exceeded` and do not cache a result.
2. Evaluate assertions against the aggregate artifact. A blocking failure
   blocks publication; a warning requires an approval comment.
3. Do not edit a stored specification or seed set to make an assertion pass.
   Create a new pinned specification with the intended change.

## Cancellation

Call the simulation cancel API or `lengeas.simulation.cancel` with the spec
digest and reason. Checkpointed partial results are retained for audit and
expire per `checkpoint_ttl_days` (default 30 days).
