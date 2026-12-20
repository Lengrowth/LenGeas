"""Checked-in Celery task catalog loading and validation."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

CATALOG_PATH = Path("packages/schemas/tasks/catalog.yaml")
TASK_NAME = re.compile(r"^lengeas\.[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
QUEUES = ("critical", "default", "simulation", "email", "maintenance")
IDEMPOTENCY_SCOPES = ("task", "args", "none")


class TaskCatalogError(ValueError):
    """The task catalog or a queried task violated the catalog contract."""


@dataclass(frozen=True, slots=True)
class TaskSpec:
    name: str
    queue: str
    idempotency: str
    idempotency_key: str | None
    max_retries: int
    backoff_s: int
    backoff_max_s: int
    soft_time_limit_s: int
    time_limit_s: int
    dead_letter: bool
    owner: str
    runbook: str


@dataclass(frozen=True, slots=True)
class TaskCatalog:
    specs: dict[str, TaskSpec]
    queues: tuple[str, ...]
    broker_policy: dict[str, Any]
    digest: str

    def spec(self, name: str) -> TaskSpec:
        found = self.specs.get(name)
        if found is None:
            raise TaskCatalogError("task_not_registered")
        return found

    def by_queue(self, queue: str) -> tuple[TaskSpec, ...]:
        return tuple(spec for spec in self.specs.values() if spec.queue == queue)


def _validate(spec: dict[str, Any]) -> TaskSpec:
    name = str(spec.get("name", ""))
    if not TASK_NAME.fullmatch(name):
        raise TaskCatalogError("task_name_invalid")
    queue = str(spec.get("queue", ""))
    if queue not in QUEUES:
        raise TaskCatalogError("task_queue_invalid")
    idempotency = str(spec.get("idempotency", ""))
    if idempotency not in IDEMPOTENCY_SCOPES:
        raise TaskCatalogError("task_idempotency_invalid")
    key = spec.get("idempotency_key")
    if idempotency == "none" and key is not None:
        raise TaskCatalogError("task_idempotency_key_forbidden")
    if idempotency != "none" and not isinstance(key, str):
        raise TaskCatalogError("task_idempotency_key_required")
    soft = int(spec.get("soft_time_limit_s", 0))
    hard = int(spec.get("time_limit_s", 0))
    if soft < 1 or hard <= soft:
        raise TaskCatalogError("task_time_limit_invalid")
    retries = int(spec.get("max_retries", 0))
    if retries < 0:
        raise TaskCatalogError("task_retries_invalid")
    backoff = int(spec.get("backoff_s", 0))
    backoff_max = int(spec.get("backoff_max_s", 0))
    if backoff < 0 or backoff_max < backoff:
        raise TaskCatalogError("task_backoff_invalid")
    runbook = str(spec.get("runbook", ""))
    if not runbook.startswith("docs/runbooks/"):
        raise TaskCatalogError("task_runbook_invalid")
    return TaskSpec(
        name,
        queue,
        idempotency,
        key if key is None else str(key),
        retries,
        backoff,
        backoff_max,
        soft,
        hard,
        bool(spec.get("dead_letter", True)),
        str(spec.get("owner", "")) or "platform_operations_owner",
        runbook,
    )


def load_task_catalog(path: Path | str | None = None) -> TaskCatalog:
    source = Path(__file__).resolve().parents[2] / CATALOG_PATH if path is None else Path(path)
    try:
        document = yaml.safe_load(source.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise TaskCatalogError("task_catalog_yaml_invalid") from error
    if not isinstance(document, dict):
        raise TaskCatalogError("task_catalog_document_invalid")
    queues = tuple(str(queue) for queue in document.get("queues", {}))
    if set(queues) != set(QUEUES) or len(queues) != len(QUEUES):
        raise TaskCatalogError("task_catalog_queues_invalid")
    broker_policy = dict(document.get("broker_policy", {}))
    for field in ("queue_type", "publisher_confirms", "acks", "reject_on_worker_lost"):
        if field not in broker_policy:
            raise TaskCatalogError("task_catalog_broker_policy_incomplete")
    if broker_policy.get("queue_type") != "quorum" or broker_policy.get("acks") != "late":
        raise TaskCatalogError("task_catalog_broker_policy_invalid")
    specs: dict[str, TaskSpec] = {}
    for raw in document.get("tasks", []):
        spec = _validate(dict(raw))
        if spec.name in specs:
            raise TaskCatalogError("task_catalog_duplicate")
        specs[spec.name] = spec
    if not specs:
        raise TaskCatalogError("task_catalog_tasks_missing")
    digest_input = {
        "queues": list(queues),
        "broker_policy": broker_policy,
        "tasks": [asdict(spec) for spec in (specs[name] for name in sorted(specs))],
    }
    digest = hashlib.sha256(
        json.dumps(digest_input, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return TaskCatalog(specs, queues, broker_policy, digest)
