"""Flower-equivalent task event metrics for Celery workers.

The canonical app emits task events; this collector turns them into the
queue-depth and task-age numbers the dashboards and alerts need without
running a separate Flower deployment. It is a pure in-process event
sink: production wires it through a ``celery_app.events.Receiver`` and
the hosted worker runs it in a capture thread.
"""

from __future__ import annotations

import threading
from typing import Any


class TaskEventMetrics:
    """Thread-safe task-event collector with queue depth and age metrics."""

    def __init__(self, *, max_completed: int = 10_000) -> None:
        if max_completed < 1:
            raise ValueError("metrics_capacity_invalid")
        self._lock = threading.RLock()
        self._in_flight: dict[str, dict[str, Any]] = {}
        self._completed: list[dict[str, Any]] = []
        self._failures: list[dict[str, Any]] = []
        self._max_completed = max_completed

    def observe(self, event: dict[str, Any]) -> None:
        """Apply one Celery task event (sent/received/started/succeeded/...)."""
        kind = str(event.get("type", ""))
        uuid = str(event.get("uuid", ""))
        if not uuid:
            return
        with self._lock:
            if kind in {"task-sent", "task-received", "task-started"}:
                record = self._in_flight.get(uuid)
                if record is None:
                    record = {
                        "uuid": uuid,
                        "name": str(event.get("name", "")),
                        "queue": str(event.get("queue", "default")),
                        "sent_at": event.get("timestamp"),
                        "state": "queued",
                    }
                    self._in_flight[uuid] = record
                if kind == "task-started":
                    record["state"] = "running"
                if kind == "task-received":
                    record["state"] = "received"
            elif kind in {"task-succeeded", "task-failed", "task-revoked", "task-rejected"}:
                record = self._in_flight.pop(uuid, None) or {
                    "uuid": uuid,
                    "name": str(event.get("name", "")),
                    "queue": "default",
                    "sent_at": event.get("timestamp"),
                    "state": "unknown",
                }
                record["state"] = (
                    "succeeded"
                    if kind == "task-succeeded"
                    else "failed"
                    if kind == "task-failed"
                    else "revoked"
                    if kind == "task-revoked"
                    else "rejected"
                )
                record["finished_at"] = event.get("timestamp")
                self._completed.append(record)
                if len(self._completed) > self._max_completed:
                    self._completed = self._completed[-self._max_completed :]
                if kind == "task-failed":
                    self._failures.append(record)

    def queue_depth(self, *, queue: str | None = None) -> int:
        with self._lock:
            return sum(
                1
                for record in self._in_flight.values()
                if queue is None or record.get("queue") == queue
            )

    def depth_by_queue(self) -> dict[str, int]:
        with self._lock:
            depth: dict[str, int] = {}
            for record in self._in_flight.values():
                name = str(record.get("queue", "default"))
                depth[name] = depth.get(name, 0) + 1
            return depth

    def oldest_queued_age_seconds(self, now: float, *, queue: str | None = None) -> float:
        with self._lock:
            ages = [
                now - float(record.get("sent_at") or now)
                for record in self._in_flight.values()
                if queue is None or record.get("queue") == queue
            ]
            return max(ages, default=0.0)

    def snapshot(self, now: float) -> dict[str, Any]:
        with self._lock:
            return {
                "in_flight": len(self._in_flight),
                "depth_by_queue": self.depth_by_queue(),
                "oldest_queued_age_seconds": self.oldest_queued_age_seconds(now),
                "failed": len(self._failures),
                "completed": len(self._completed),
            }
