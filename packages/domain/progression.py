"""Progression graphs with dependency, exclusivity, repeat, and reachability rules."""

from __future__ import annotations

import hashlib
import re
import threading
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7
from packages.domain.player_state import PlayerStateScope

MAX_GRAPH_NODES = 10_000
REPEAT_POLICIES = frozenset({"once", "repeatable", "cooldown"})
STABLE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
ACTIVE_STATUSES = frozenset({"unlocked", "completed"})


class ProgressionError(ValueError):
    """A progression graph or unlock operation violated its contract."""


@dataclass(frozen=True, slots=True)
class ProgressionNode:
    node_id: str
    graph_id: str
    node_type: str = "node"
    dependencies: tuple[str, ...] = ()
    children: tuple[str, ...] = ()
    exclusive_group: str | None = None
    repeat_policy: str = "once"
    repeat_cooldown_ms: int = 0
    entry: bool = False
    required: bool = False

    def __post_init__(self) -> None:
        if not self.node_id or not STABLE_ID_PATTERN.fullmatch(self.node_id):
            raise ProgressionError("invalid_progression_node_id")
        if not self.graph_id or not STABLE_ID_PATTERN.fullmatch(self.graph_id):
            raise ProgressionError("invalid_progression_graph_id")
        if self.dependencies and len(set(self.dependencies)) != len(self.dependencies):
            raise ProgressionError("duplicate_progression_dependency")
        if self.children and len(set(self.children)) != len(self.children):
            raise ProgressionError("duplicate_progression_child")
        if self.repeat_policy not in REPEAT_POLICIES:
            raise ProgressionError("invalid_repeat_policy")
        if self.repeat_cooldown_ms < 0 or (
            self.repeat_policy != "cooldown" and self.repeat_cooldown_ms
        ):
            raise ProgressionError("invalid_repeat_cooldown")


@dataclass(frozen=True, slots=True)
class ProgressionGraph:
    """Validated directed acyclic graph with deterministic traversal order."""

    graph_id: str
    nodes: Mapping[str, ProgressionNode]

    @classmethod
    def build(
        cls, graph_id: str, nodes: Iterable[ProgressionNode | Mapping[str, Any]]
    ) -> ProgressionGraph:
        definitions: dict[str, ProgressionNode] = {}
        for raw in nodes:
            node = (
                raw
                if isinstance(raw, ProgressionNode)
                else ProgressionNode(
                    str(raw.get("id", raw.get("node_id", ""))),
                    str(raw.get("graph_id", graph_id)),
                    str(raw.get("node_type", "node")),
                    tuple(str(item) for item in raw.get("dependencies", ())),
                    tuple(str(item) for item in raw.get("children", ())),
                    (
                        str(raw["exclusive_group"])
                        if raw.get("exclusive_group") not in (None, "")
                        else None
                    ),
                    str(raw.get("repeat_policy", "once")),
                    int(raw.get("repeat_cooldown_ms", 0)),
                    bool(raw.get("entry", False)),
                    bool(raw.get("required", False)),
                )
            )
            if node.graph_id != graph_id:
                raise ProgressionError("progression_graph_id_mismatch")
            if node.node_id in definitions:
                raise ProgressionError("duplicate_progression_node")
            definitions[node.node_id] = node
        if not definitions:
            raise ProgressionError("empty_progression_graph")
        if len(definitions) > MAX_GRAPH_NODES:
            raise ProgressionError("progression_graph_too_large")
        for node in definitions.values():
            for reference in (*node.dependencies, *node.children):
                if reference not in definitions:
                    raise ProgressionError("progression_reference_missing")
        graph = cls(graph_id, dict(definitions))
        graph._reject_cycles()
        graph._reject_contradictions()
        graph._reject_unreachable_required()
        return graph

    def _edges(self) -> dict[str, set[str]]:
        edges: dict[str, set[str]] = defaultdict(set)
        for node in self.nodes.values():
            for dependency in node.dependencies:
                edges[dependency].add(node.node_id)
            for child in node.children:
                edges[node.node_id].add(child)
        return edges

    def _roots(self) -> set[str]:
        """Explicit entry nodes; publication reachability starts here."""
        return {node.node_id for node in self.nodes.values() if node.entry}

    def _reject_cycles(self) -> None:
        edges = self._edges()
        color: dict[str, int] = {node_id: 0 for node_id in self.nodes}
        for origin in sorted(self.nodes):
            if color[origin]:
                continue
            color[origin] = 1
            stack: list[tuple[str, Any]] = [(origin, iter(sorted(edges.get(origin, ()))))]
            while stack:
                node_id, neighbors = stack[-1]
                advanced = False
                for neighbor in neighbors:
                    state = color[neighbor]
                    if state == 1:
                        raise ProgressionError("progression_cycle_detected")
                    if state == 0:
                        color[neighbor] = 1
                        stack.append((neighbor, iter(sorted(edges.get(neighbor, ())))))
                        advanced = True
                        break
                if not advanced:
                    color[node_id] = 2
                    stack.pop()

    def _reject_contradictions(self) -> None:
        groups: dict[str, list[ProgressionNode]] = defaultdict(list)
        for node in self.nodes.values():
            if node.exclusive_group is not None:
                groups[node.exclusive_group].append(node)
        for _, members in sorted(groups.items()):
            required = [node.node_id for node in members if node.required]
            if len(required) > 1:
                raise ProgressionError("progression_exclusive_group_contradiction")
            member_ids = {node.node_id for node in members}
            for node in members:
                if set(node.dependencies) & member_ids:
                    raise ProgressionError("progression_exclusive_group_contradiction")

    def _reject_unreachable_required(self) -> None:
        edges = self._edges()
        reachable: set[str] = set()
        pending = sorted(self._roots())
        while pending:
            node_id = pending.pop()
            if node_id in reachable:
                continue
            reachable.add(node_id)
            pending.extend(edges.get(node_id, ()))
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            if node.required and node_id not in reachable:
                raise ProgressionError("required_progression_node_unreachable")

    def topological_order(self) -> tuple[str, ...]:
        """Return a stable topological order with node ID as tie-breaker."""
        edges = self._edges()
        indegree = {node_id: 0 for node_id in self.nodes}
        for targets in edges.values():
            for target in targets:
                indegree[target] += 1
        ready = sorted(node_id for node_id, degree in indegree.items() if degree == 0)
        order: list[str] = []
        while ready:
            node_id = ready.pop(0)
            order.append(node_id)
            for neighbor in sorted(edges.get(node_id, ())):
                indegree[neighbor] -= 1
                if indegree[neighbor] == 0:
                    ready.append(neighbor)
            ready.sort()
        if len(order) != len(self.nodes):
            raise ProgressionError("progression_cycle_detected")
        return tuple(order)

    def exclusive_members(self, group_id: str) -> frozenset[str]:
        return frozenset(
            node.node_id for node in self.nodes.values() if node.exclusive_group == group_id
        )


@dataclass(frozen=True, slots=True)
class NodeProgress:
    node_id: str
    status: str
    unlocked_at: datetime | None = None
    times_unlocked: int = 0
    completed_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "status": self.status,
            "unlocked_at": self.unlocked_at.isoformat().replace("+00:00", "Z")
            if self.unlocked_at
            else None,
            "times_unlocked": self.times_unlocked,
            "completed_at": self.completed_at.isoformat().replace("+00:00", "Z")
            if self.completed_at
            else None,
        }


@dataclass(frozen=True, slots=True)
class ProgressionReceipt:
    receipt_id: str
    graph_id: str
    node_id: str
    status: str
    state_version: int
    times_unlocked: int
    event_ids: tuple[str, ...]
    occurred_at: datetime
    idempotency_key: str

    def as_public_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "graph_id": self.graph_id,
            "node_id": self.node_id,
            "status": self.status,
            "state_version": self.state_version,
            "times_unlocked": self.times_unlocked,
            "event_ids": list(self.event_ids),
            "occurred_at": self.occurred_at.isoformat().replace("+00:00", "Z"),
        }


@dataclass(frozen=True, slots=True)
class ProgressionEvent:
    event_id: str
    event_type: str
    graph_id: str
    node_id: str
    status: str
    occurred_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "type": self.event_type,
            "graph_id": self.graph_id,
            "node_id": self.node_id,
            "status": self.status,
            "occurred_at": self.occurred_at.isoformat().replace("+00:00", "Z"),
        }


def projection_from_events(graph_id: str, events: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Rebuild node progress from ordered progression events (event projector)."""
    nodes: dict[str, NodeProgress] = {}
    state_version = 0
    for event in events:
        if str(event.get("graph_id", "")) != graph_id:
            continue
        event_type = str(event.get("type", ""))
        node_id = str(event.get("node_id", ""))
        if not node_id:
            continue
        current = nodes.get(node_id, NodeProgress(node_id, "locked"))
        occurred_at = _event_time(event.get("occurred_at"))
        if event_type == "progression.node_unlocked.v1":
            nodes[node_id] = NodeProgress(
                node_id,
                "unlocked",
                occurred_at,
                current.times_unlocked + 1,
                current.completed_at,
            )
            state_version += 1
        elif event_type == "progression.node_completed.v1":
            nodes[node_id] = NodeProgress(
                node_id,
                "completed",
                current.unlocked_at,
                current.times_unlocked,
                occurred_at,
            )
            state_version += 1
    return {
        "graph_id": graph_id,
        "state_version": state_version,
        "nodes": {node_id: nodes[node_id].as_dict() for node_id in sorted(nodes)},
    }


def _event_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value or "")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class InMemoryProgressionRepository:
    """Thread-safe progression adapter; production persistence uses Mongo transactions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._nodes: dict[tuple[str, str, str, str], dict[str, NodeProgress]] = {}
        self._versions: dict[tuple[str, str, str, str], int] = {}
        self._idempotency: dict[
            tuple[str, str, str, str, str, str], tuple[str, ProgressionReceipt]
        ] = {}
        self._events: list[dict[str, Any]] = []

    @staticmethod
    def _key(scope: PlayerStateScope, graph_id: str) -> tuple[str, str, str, str]:
        return (scope.studio_id, scope.game_id, scope.player_id, graph_id)

    def _progress(self, scope: PlayerStateScope, graph_id: str, node_id: str) -> NodeProgress:
        return self._nodes.setdefault(self._key(scope, graph_id), {}).get(
            node_id, NodeProgress(node_id, "locked")
        )

    def _record(
        self,
        scope: PlayerStateScope,
        graph_id: str,
        node_id: str,
        status: str,
        logical_now: datetime,
        *,
        increment_unlock: bool,
    ) -> ProgressionReceipt:
        key = self._key(scope, graph_id)
        current = self._progress(scope, graph_id, node_id)
        event_id = new_uuid7()
        event_type = (
            "progression.node_unlocked.v1" if increment_unlock else "progression.node_completed.v1"
        )
        updated = NodeProgress(
            node_id,
            status,
            logical_now if increment_unlock else current.unlocked_at,
            current.times_unlocked + (1 if increment_unlock else 0),
            logical_now if not increment_unlock else current.completed_at,
        )
        self._nodes[key][node_id] = updated
        version = self._versions.get(key, 0) + 1
        self._versions[key] = version
        self._events.append(
            ProgressionEvent(event_id, event_type, graph_id, node_id, status, logical_now).as_dict()
        )
        return ProgressionReceipt(
            new_uuid7(),
            graph_id,
            node_id,
            status,
            version,
            updated.times_unlocked,
            (event_id,),
            logical_now,
            "",
        )

    def unlock(
        self,
        scope: PlayerStateScope,
        graph: ProgressionGraph,
        node_id: str,
        *,
        idempotency_key: str,
        logical_now: datetime,
        requirements_met: bool,
        actor_id: str = "",
    ) -> ProgressionReceipt:
        if not idempotency_key or not actor_id:
            raise ProgressionError("progression_action_scope_required")
        node = graph.nodes.get(node_id)
        if node is None:
            raise ProgressionError("unknown_progression_node")
        if not requirements_met:
            raise ProgressionError("progression_requirements_not_met")
        fingerprint = hashlib.sha256(f"{graph.graph_id}\0{node_id}\0unlock".encode()).hexdigest()
        identity = (
            scope.studio_id,
            scope.game_id,
            scope.player_id,
            graph.graph_id,
            actor_id,
            idempotency_key,
        )
        with self._lock:
            previous = self._idempotency.get(identity)
            if previous is not None:
                if previous[0] != fingerprint:
                    raise ProgressionError("idempotency_conflict")
                return previous[1]
            progress_map = self._nodes.setdefault(self._key(scope, graph.graph_id), {})
            current = progress_map.get(node_id, NodeProgress(node_id, "locked"))
            if node.exclusive_group is not None:
                for other_id in graph.exclusive_members(node.exclusive_group):
                    if (
                        other_id != node_id
                        and progress_map.get(other_id, NodeProgress(other_id, "locked")).status
                        in ACTIVE_STATUSES
                    ):
                        raise ProgressionError("progression_exclusive_branch_locked")
            missing = [
                dependency
                for dependency in node.dependencies
                if progress_map.get(dependency, NodeProgress(dependency, "locked")).status
                not in ACTIVE_STATUSES
            ]
            if missing:
                raise ProgressionError("progression_dependencies_not_met")
            if current.status in ACTIVE_STATUSES:
                if node.repeat_policy == "once":
                    raise ProgressionError("progression_node_already_unlocked")
                if node.repeat_policy == "cooldown":
                    assert current.unlocked_at is not None
                    elapsed_ms = int((logical_now - current.unlocked_at).total_seconds() * 1000)
                    if elapsed_ms < node.repeat_cooldown_ms:
                        raise ProgressionError("progression_cooldown_active")
            receipt = self._record(
                scope, graph.graph_id, node_id, "unlocked", logical_now, increment_unlock=True
            )
            stored = ProgressionReceipt(
                receipt.receipt_id,
                receipt.graph_id,
                receipt.node_id,
                receipt.status,
                receipt.state_version,
                receipt.times_unlocked,
                receipt.event_ids,
                receipt.occurred_at,
                idempotency_key,
            )
            self._idempotency[identity] = (fingerprint, stored)
            return stored

    def complete(
        self,
        scope: PlayerStateScope,
        graph: ProgressionGraph,
        node_id: str,
        *,
        idempotency_key: str,
        logical_now: datetime,
        actor_id: str = "",
    ) -> ProgressionReceipt:
        if not idempotency_key or not actor_id:
            raise ProgressionError("progression_action_scope_required")
        if node_id not in graph.nodes:
            raise ProgressionError("unknown_progression_node")
        fingerprint = hashlib.sha256(f"{graph.graph_id}\0{node_id}\0complete".encode()).hexdigest()
        identity = (
            scope.studio_id,
            scope.game_id,
            scope.player_id,
            graph.graph_id,
            actor_id,
            idempotency_key,
        )
        with self._lock:
            previous = self._idempotency.get(identity)
            if previous is not None:
                if previous[0] != fingerprint:
                    raise ProgressionError("idempotency_conflict")
                return previous[1]
            current = self._progress(scope, graph.graph_id, node_id)
            if current.status == "completed":
                raise ProgressionError("progression_node_already_completed")
            if current.status != "unlocked":
                raise ProgressionError("progression_node_not_unlocked")
            receipt = self._record(
                scope, graph.graph_id, node_id, "completed", logical_now, increment_unlock=False
            )
            stored = ProgressionReceipt(
                receipt.receipt_id,
                receipt.graph_id,
                receipt.node_id,
                receipt.status,
                receipt.state_version,
                receipt.times_unlocked,
                receipt.event_ids,
                receipt.occurred_at,
                idempotency_key,
            )
            self._idempotency[identity] = (fingerprint, stored)
            return stored

    def projection(self, scope: PlayerStateScope, graph: ProgressionGraph) -> dict[str, Any]:
        with self._lock:
            key = self._key(scope, graph.graph_id)
            progress = self._nodes.get(key, {})
            return {
                "graph_id": graph.graph_id,
                "state_version": self._versions.get(key, 0),
                "nodes": {
                    node_id: progress.get(node_id, NodeProgress(node_id, "locked")).as_dict()
                    for node_id in sorted(graph.nodes)
                },
            }

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)
