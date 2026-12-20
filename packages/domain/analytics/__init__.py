"""Analytics domain: standard catalog, pseudonymization, ingestion, partitions."""

from packages.domain.analytics.catalog import (
    AnalyticsCatalog,
    AnalyticsCatalogError,
    load_analytics_catalog,
)
from packages.domain.analytics.ingestion import (
    AnalyticsBatch,
    AnalyticsError,
    AnalyticsIngestor,
    IngestedEvent,
    InMemoryCustomSchemaRegistry,
    InMemoryEventDedupe,
)
from packages.domain.analytics.partitions import (
    AnalyticsObjectSink,
    InMemoryAnalyticsStore,
    ParquetPartitionWriter,
    PartitionManifest,
    PartitionPublisher,
    manifest_digest,
    partition_key,
    read_partition,
)
from packages.domain.analytics.pseudonymize import PSEUDONYM_SECRET_NAME, pseudonym_player_id

__all__ = [
    "AnalyticsCatalog",
    "AnalyticsCatalogError",
    "AnalyticsError",
    "AnalyticsIngestor",
    "AnalyticsBatch",
    "AnalyticsObjectSink",
    "InMemoryAnalyticsStore",
    "InMemoryCustomSchemaRegistry",
    "InMemoryEventDedupe",
    "IngestedEvent",
    "ParquetPartitionWriter",
    "PartitionManifest",
    "PartitionPublisher",
    "PSEUDONYM_SECRET_NAME",
    "load_analytics_catalog",
    "manifest_digest",
    "partition_key",
    "pseudonym_player_id",
    "read_partition",
]
