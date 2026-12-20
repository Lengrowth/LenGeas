output "contract" {
  description = "Machine-readable module contract and control assertions."
  value       = terraform_data.contract.output
}

output "enabled" {
  description = "Whether this module was enabled for the plan/apply."
  value       = var.enabled
}

output "cluster_arn" {
  value = try(aws_msk_serverless_cluster.this[0].arn, null)
}

output "topics" {
  description = "Topic catalog contract for the checked-in event catalog."
  value       = terraform_data.topics.output
}

output "lag_alarm_contract" {
  description = "Consumer-lag alarm and event-publication SLO contract."
  value       = terraform_data.lag_alarm_contract.output
}

output "producer_policy_arn" {
  value = try(aws_iam_policy.producer[0].arn, null)
}

output "consumer_policy_arn" {
  value = try(aws_iam_policy.consumer[0].arn, null)
}
