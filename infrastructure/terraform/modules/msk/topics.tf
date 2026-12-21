# Phase 10 topic contract. MSK Serverless creates topics on first use, so the
# topic catalog is a reviewed contract resource (not a per-topic resource):
# every domain here must match an entry in packages/schemas/events/catalog.yaml.
locals {
  # Retention days mirror the maximum catalog retention per domain.
  topic_retention_days = {
    achievement    = 365
    asset          = 90
    cross_game     = 365
    definition     = 30
    economy        = 730
    entitlement    = 365
    experiment     = 365
    identity       = 365
    integrity      = 365
    inventory      = 730
    liveops        = 90
    localization   = 90
    match          = 30
    monetization   = 365
    notification   = 365
    privacy        = 365
    progression    = 365
    publishing     = 365
    quest          = 365
    realtime       = 30
    reconciliation = 365
    registry       = 3650
    remote         = 90
    runtime        = 90
    session        = 90
    social         = 90
    studio         = 365
    sync           = 90
    timer          = 365
  }
  topic_domains    = keys(local.topic_retention_days)
  producer_actions = ["kafka:Connect", "kafka:WriteData", "kafka:DescribeTopic"]
  consumer_actions = [
    "kafka:Connect",
    "kafka:ReadData",
    "kafka:DescribeTopic",
    "kafka:DescribeGroup",
    "kafka:AlterGroup",
  ]
  cluster_arn = var.enabled ? aws_msk_serverless_cluster.this[0].arn : "arn:aws:kafka:${var.region}:000000000000:cluster/lengeas-${var.environment}-events/00000000-0000-0000-0000-000000000000"
}

resource "terraform_data" "topics" {
  input = {
    template       = "lengeas/${var.environment}/${join(",", local.topic_domains)}/v1"
    topic_format   = "lengeas.<environment>.<domain>.v1"
    dead_letter    = "lengeas.<environment>.<domain>.dlq.v1"
    player_key     = "game_id:player_id"
    match_key      = "match_id"
    retention_days = local.topic_retention_days
    producer_id    = "outbox-publisher"
    idempotence    = "per-producer per-partition-key sequence; broker deduplicates replays"
    catalog_digest = var.catalog_digest
  }
}

resource "terraform_data" "dead_letter_streams" {
  for_each = var.enabled ? toset(local.topic_domains) : toset([])
  input = {
    domain     = each.value
    topic      = "lengeas-${var.environment}-${each.value}-dlq-v1"
    retention  = 365
    sink_owner = "platform_operations_owner"
  }
}

# Least-privilege IAM: producers may only write and consumers may only read the
# environment's own cluster. Policies are created only when the module is
# enabled; the documents below are plan-safe for the disabled roots.
data "aws_iam_policy_document" "producer" {
  count = var.enabled && length(var.producer_role_arns) > 0 ? 1 : 0
  statement {
    sid       = "OutboxPublish"
    effect    = "Allow"
    actions   = local.producer_actions
    resources = [local.cluster_arn, "${local.cluster_arn}/*"]
  }
}

data "aws_iam_policy_document" "consumer" {
  count = var.enabled && length(var.consumer_role_arns) > 0 ? 1 : 0
  statement {
    sid       = "ProjectConsume"
    effect    = "Allow"
    actions   = local.consumer_actions
    resources = [local.cluster_arn, "${local.cluster_arn}/*"]
  }
}

resource "aws_iam_policy" "producer" {
  count  = var.enabled && length(var.producer_role_arns) > 0 ? 1 : 0
  name   = "lengeas-${var.environment}-msk-producer"
  policy = data.aws_iam_policy_document.producer[0].json
}

resource "aws_iam_policy" "consumer" {
  count  = var.enabled && length(var.consumer_role_arns) > 0 ? 1 : 0
  name   = "lengeas-${var.environment}-msk-consumer"
  policy = data.aws_iam_policy_document.consumer[0].json
}

# Lag metric contract: consumer offsets are exported by the event-projector and
# alarmed by the observability module; the broker itself exposes no CloudWatch
# per-topic lag, so the checked-in catalog and dashboards carry the threshold.
resource "terraform_data" "lag_alarm_contract" {
  input = {
    metric            = "lengeas_consumer_lag_records"
    page_threshold    = 60000
    page_window_s     = 300
    runbook           = "docs/runbooks/kafka-lag.md"
    publication_slo   = "99.9% of committed outbox events reach MSK within 60 seconds"
    stall_job_cadence = "daily"
  }
}
