"""Hourly Parquet partitions with deterministic bytes and content addressing."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from packages.domain.analytics.ingestion import SCHEMA_MAJOR, IngestedEvent

ARROW_TYPES: dict[str, pa.DataType] = {
    "string": pa.string(),
    "integer": pa.int64(),
    "number": pa.float64(),
    "boolean": pa.bool_(),
}


def partition_key(
    environment: str,
    game_id: str,
    occurred_at: datetime,
    event_name: str,
    schema_major: int = SCHEMA_MAJOR,
) -> str:
    """`environment/game_id/date/hour/event_type/schema_major` layout."""
    if not environment or not game_id or not event_name:
        raise ValueError("partition_scope_required")
    date = occurred_at.strftime("%Y-%m-%d")
    hour = occurred_at.strftime("%H")
    return f"{environment}/{game_id}/{date}/{hour}/{event_name}/schema_major={schema_major}"


class AnalyticsObjectSink(Protocol):
    def put(self, key: str, payload: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def keys(self, prefix: str) -> tuple[str, ...]: ...


class InMemoryAnalyticsStore:
    """Thread-safe object store used by deterministic suites."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._objects: dict[str, bytes] = {}

    def put(self, key: str, payload: bytes) -> None:
        with self._lock:
            existing = self._objects.get(key)
            if existing is not None and existing != payload:
                raise ValueError("analytics_key_collision")
            self._objects[key] = payload

    def get(self, key: str) -> bytes:
        with self._lock:
            payload = self._objects.get(key)
        if payload is None:
            raise KeyError(key)
        return payload

    def keys(self, prefix: str) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(key for key in self._objects if key.startswith(prefix)))


class ParquetPartitionWriter:
    """Deterministic Parquet bytes for one partition of analytics rows."""

    def write(self, events: Sequence[IngestedEvent]) -> bytes:
        if not events:
            raise ValueError("partition_rows_required")
        first = events[0]
        columns: dict[str, pa.Array] = {}
        ordered = sorted(events, key=lambda event: event.event_id)
        columns["event_id"] = pa.array([event.event_id for event in ordered])
        columns["event"] = pa.array([event.analytics_event for event in ordered])
        columns["game_id"] = pa.array([event.game_id for event in ordered])
        columns["player_pseudonym"] = pa.array([event.player_pseudonym for event in ordered])
        columns["occurred_at"] = pa.array([event.occurred_at.isoformat() for event in ordered])
        columns["trusted"] = pa.array([event.trusted for event in ordered])
        columns["source"] = pa.array([event.source for event in ordered])
        payload_keys = sorted({key for event in ordered for key in event.payload})
        for key in payload_keys:
            columns[f"payload_{key}"] = pa.array(
                [event.payload.get(key) for event in ordered], type=pa.string()
            )
        del first
        table = pa.table({name: array for name, array in columns.items()})
        sink = pa.BufferOutputStream()
        pq.write_table(
            table,
            sink,
            compression="zstd",
            use_dictionary=False,
            write_statistics=True,
            row_group_size=10_000,
            version="2.6",
        )
        return bytes(sink.getvalue())


@dataclass(frozen=True, slots=True)
class PartitionManifest:
    partition: str
    object_key: str
    digest: str
    row_count: int
    first_event_id: str
    last_event_id: str
    written_at: str


class PartitionPublisher:
    """Group a flushed batch into hourly partitions and publish them."""

    def __init__(
        self,
        store: AnalyticsObjectSink,
        writer: ParquetPartitionWriter | None = None,
        *,
        environment: str,
    ) -> None:
        self._store = store
        self._writer = writer or ParquetPartitionWriter()
        self._environment = environment

    def publish(self, events: Sequence[IngestedEvent]) -> tuple[PartitionManifest, ...]:
        grouped: dict[str, list[IngestedEvent]] = {}
        for event in events:
            key = partition_key(
                self._environment, event.game_id, event.occurred_at, event.analytics_event
            )
            grouped.setdefault(key, []).append(event)
        manifests: list[PartitionManifest] = []
        for key in sorted(grouped):
            rows = grouped[key]
            payload = self._writer.write(rows)
            digest = hashlib.sha256(payload).hexdigest()
            object_key = f"{key}/part-{digest}.parquet"
            self._store.put(object_key, payload)
            ordered = sorted(rows, key=lambda event: event.event_id)
            manifests.append(
                PartitionManifest(
                    key,
                    object_key,
                    digest,
                    len(rows),
                    ordered[0].event_id,
                    ordered[-1].event_id,
                    rows[0].occurred_at.isoformat(),
                )
            )
        return tuple(manifests)


def read_partition(store: AnalyticsObjectSink, object_key: str) -> list[dict[str, Any]]:
    """Read one partition back into rows (governed query path helper)."""
    table = pq.read_table(pa.BufferReader(store.get(object_key)))
    return [dict(row) for row in table.to_pylist()]


def manifest_digest(manifests: Sequence[PartitionManifest]) -> str:
    import json

    payload = json.dumps(
        [
            {
                "partition": manifest.partition,
                "object_key": manifest.object_key,
                "digest": manifest.digest,
                "row_count": manifest.row_count,
            }
            for manifest in manifests
        ],
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def partition_manifest_rows(
    manifests: Iterable[PartitionManifest],
) -> Mapping[str, int]:
    return {manifest.object_key: manifest.row_count for manifest in manifests}
