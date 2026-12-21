"""Headless simulation package: strategies, runner, metrics, and corpus."""

from packages.simulation.metrics import (
    ModelBehavior,
    SampleOutcome,
    SimulationRunnerError,
    aggregate_samples,
    metric_numeric,
    sampled_trace,
    simulate_sample,
)
from packages.simulation.runner import (
    InMemorySimulationCheckpointStore,
    SimulationCheckpoint,
    SimulationCheckpointStore,
    SimulationInterrupted,
    SimulationResult,
    SimulationRunner,
)
from packages.simulation.strategies import (
    ACTIONS,
    VisibleState,
    choose_action,
    unlock_cost,
    upgrade_cost,
)

__all__ = [
    "ACTIONS",
    "InMemorySimulationCheckpointStore",
    "ModelBehavior",
    "SampleOutcome",
    "SimulationCheckpoint",
    "SimulationCheckpointStore",
    "SimulationInterrupted",
    "SimulationResult",
    "SimulationRunner",
    "SimulationRunnerError",
    "VisibleState",
    "aggregate_samples",
    "choose_action",
    "metric_numeric",
    "sampled_trace",
    "simulate_sample",
    "unlock_cost",
    "upgrade_cost",
]
