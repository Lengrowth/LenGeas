# Phase 10 analytics lake: Cloudflare Pipelines into R2 Iceberg through the
# Basin Catalog (R2 Data Catalog), plus the governed R2 SQL query contract.
# All resources are gated behind var.enabled exactly like the buckets; the
# environment roots stay plan-safe until the owner activates the phase-02 gate.
# Resource names follow the documented Basin Pipelines Terraform contract:
# https://developers.cloudflare.com/basin-pipelines/reference/terraform/

locals {
  analytics_enabled = var.enabled && contains(var.bucket_names, "analytics")
}

# Basin Catalog over the analytics bucket: the Iceberg table authority.
resource "cloudflare_r2_data_catalog" "analytics" {
  count       = local.analytics_enabled ? 1 : 0
  account_id  = var.account_id
  bucket_name = cloudflare_r2_bucket.this["analytics"].name
}

# Scoped sink token: bucket-item write plus data-catalog write only.
data "cloudflare_account_api_token_permission_groups_list" "r2_bucket_item_write" {
  count      = local.analytics_enabled ? 1 : 0
  account_id = var.account_id
  name       = "Workers R2 Storage Bucket Item Write"
}

data "cloudflare_account_api_token_permission_groups_list" "r2_data_catalog_write" {
  count      = local.analytics_enabled ? 1 : 0
  account_id = var.account_id
  name       = "Workers R2 Data Catalog Write"
}

resource "cloudflare_account_token" "analytics_sink" {
  count      = local.analytics_enabled ? 1 : 0
  name       = "lengeas-${var.environment}-analytics-pipeline-sink"
  account_id = var.account_id
  policies = [{
    effect = "allow"
    permission_groups = [
      { id = data.cloudflare_account_api_token_permission_groups_list.r2_bucket_item_write[0].result[0].id },
      { id = data.cloudflare_account_api_token_permission_groups_list.r2_data_catalog_write[0].result[0].id },
    ]
    resources = jsonencode({
      "com.cloudflare.api.account.${var.account_id}" = "*"
    })
  }]
}

# Ingestion stream: newline-delimited JSON over authenticated HTTP.
resource "cloudflare_pipeline_stream" "analytics_events" {
  count      = local.analytics_enabled ? 1 : 0
  account_id = var.account_id
  name       = "lengeas-${var.environment}-analytics-events"
  format = {
    type = "json"
  }
  schema = {
    fields = [
      { name = "event_id", type = "json", required = true },
      { name = "event", type = "json", required = true },
      { name = "environment", type = "json", required = true },
      { name = "game_id", type = "json", required = true },
      { name = "player_pseudonym", type = "json", required = true },
      { name = "occurred_at", type = "json", required = true },
      { name = "trusted", type = "json", required = true },
      { name = "source", type = "json", required = true },
      { name = "payload", type = "json", required = true },
    ]
  }
  http = {
    enabled        = true
    authentication = true
    cors           = {}
  }
  worker_binding = {
    enabled = false
  }
}

# Sink: Parquet into the catalog's Iceberg table.
resource "cloudflare_pipeline_sink" "analytics_events" {
  count      = local.analytics_enabled ? 1 : 0
  account_id = var.account_id
  name       = "lengeas-${var.environment}-analytics-events-sink"
  type       = "r2_data_catalog"
  format = {
    type = "parquet"
  }
  schema = {
    fields = []
  }
  config = {
    account_id = var.account_id
    bucket     = cloudflare_r2_bucket.this["analytics"].name
    table_name = cloudflare_r2_data_catalog.analytics[0].name
    token      = cloudflare_account_token.analytics_sink[0].value
  }
}

# The pipeline SQL contract: the documented columns flow from stream to sink.
resource "cloudflare_pipeline" "analytics_events" {
  count      = local.analytics_enabled ? 1 : 0
  account_id = var.account_id
  name       = "lengeas-${var.environment}-analytics-events-pipeline"
  sql        = "INSERT INTO ${cloudflare_pipeline_sink.analytics_events[0].name} SELECT * FROM ${cloudflare_pipeline_stream.analytics_events[0].name}"
}

# R2 SQL / governed query adapter contract. R2 SQL credentials are issued by
# the Basin Catalog (secret names only; values never enter Terraform state):
# R2_SQL_ACCESS_KEY_ID, R2_SQL_SECRET_ACCESS_KEY, R2_SQL_ENDPOINT.
resource "terraform_data" "analytics_query_contract" {
  input = {
    query_path        = "apps/api/app/analytics_api.py"
    catalog_table     = "analytics_events"
    partition_layout  = "environment/game_id/date/hour/event_type/schema_major"
    privacy_threshold = 25
    export_fallback   = "Parquet object export through the governed API when R2 SQL is unavailable"
    retention_days    = 730
    compaction        = "catalog-managed maintenance; snapshots retained per provider defaults"
  }
}
