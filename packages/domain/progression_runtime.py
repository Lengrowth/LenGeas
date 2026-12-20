"""Translate trusted Phase 05 unlock effects into Phase 07 progression commands."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from packages.domain.progression import ProgressionError
from packages.runtime.src.lengeas_runtime.actions import ActionPlan


@dataclass(frozen=True, slots=True)
class ProgressionCommands:
    """Trusted runtime plan operations converted into progression commands."""

    unlocks: tuple[str, ...] = ()
    objective_completions: tuple[tuple[str, str], ...] = ()


def _path_segments(path: str | None) -> tuple[str, ...]:
    if path is None:
        raise ProgressionError("runtime_progression_target_invalid")
    return tuple(path.split("."))


def commands_from_effects(plan: ActionPlan) -> ProgressionCommands:
    """Accept only `unlock` and `complete_objective` effects.

    Direct state effects against progression or quest paths require their
    atomic domain handler; a client-controlled status write is never accepted.
    """
    if not plan.allowed:
        raise ProgressionError("runtime_action_denied")
    unlocks: list[str] = []
    completions: list[tuple[str, str]] = []
    for operation in plan.effects:
        segments = _path_segments(operation.path)
        prefix = segments[0] if segments else ""
        if prefix not in {"progression", "quest"}:
            continue
        if operation.kind == "unlock":
            if prefix != "progression" or len(segments) < 2 or not segments[1]:
                raise ProgressionError("runtime_progression_target_invalid")
            unlocks.append(segments[1])
            continue
        if operation.kind == "complete_objective":
            if prefix != "quest" or len(segments) < 3 or not segments[1] or not segments[2]:
                raise ProgressionError("runtime_objective_target_invalid")
            completions.append((segments[1], segments[2]))
            continue
        raise ProgressionError("runtime_progression_effect_must_use_domain_handler")
    seen_unlocks = set()
    for node_id in unlocks:
        if node_id in seen_unlocks:
            raise ProgressionError("runtime_duplicate_unlock_target")
        seen_unlocks.add(node_id)
    seen_completions: set[tuple[str, str]] = set()
    for target in completions:
        if target in seen_completions:
            raise ProgressionError("runtime_duplicate_objective_target")
        seen_completions.add(target)
    return ProgressionCommands(tuple(unlocks), tuple(completions))


def progression_reward_from_runtime_plan(plan: ActionPlan) -> Mapping[str, Any]:
    """Return typed unlock reward entries expanded by the frozen reward handlers."""
    if not plan.allowed:
        raise ProgressionError("runtime_action_denied")
    entries: list[Mapping[str, Any]] = []
    for operation in plan.rewards:
        if operation.kind != "grant_unlock":
            raise ProgressionError("runtime_reward_requires_domain_handler")
        from packages.runtime.src.lengeas_runtime.serialization import thaw_value

        payload = thaw_value(operation.value)
        if not isinstance(payload, Mapping):
            raise ProgressionError("runtime_reward_payload_invalid")
        target = payload.get("target")
        if not isinstance(target, Mapping) or target.get("kind") != "progression":
            raise ProgressionError("runtime_unlock_target_invalid")
        node_id = str(target.get("id", ""))
        if not node_id:
            raise ProgressionError("runtime_unlock_target_invalid")
        entries.append(
            {
                "kind": "unlock",
                "graph_id": str(target.get("graph_id", payload.get("graph_id", ""))),
                "node_id": node_id,
            }
        )
    return {"entries": tuple(entries)}
