# Simulation ECS module

Phase 11 simulation workers run Celery's `simulation` queue on the dedicated
`simulation` ECS capacity provider. The module is disabled by default under
ADR-0011 and follows the Phase 02 module contract (`terraform_data.contract`).
Enabled plans require an immutable image digest, three private subnets, an
ECS security group, and task/execution roles. The contract records the
checkpointed Spot recovery boundary, R2 artifact layout, and runbook.
