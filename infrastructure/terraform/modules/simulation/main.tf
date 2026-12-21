terraform {
  required_version = "= 1.15.8"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.62.0"
    }
  }
}

resource "terraform_data" "contract" {
  input = {
    module              = "simulation"
    environment         = var.environment
    enabled             = var.enabled
    ownership           = var.tags.OwnerRole
    cost_center         = var.tags.CostCenter
    controls            = var.controls
    queue               = "simulation"
    capacity_provider   = var.capacity_provider
    checkpoint_store    = "simulation_checkpoints"
    artifact_layout     = "<studio_id>/<game_id>/<artifact_type>/<digest>"
    artifact_kinds      = ["inputs", "logs", "aggregate", "sampled_trace", "environment", "assertions"]
    spot_recovery       = "checkpointed samples resume without duplicate execution"
    result_cache        = "repeated specifications return the stored content-addressed result"
    checkpoint_ttl_days = var.checkpoint_ttl_days
    runbook             = var.runbook
  }
}

resource "aws_cloudwatch_log_group" "simulation" {
  count             = var.enabled ? 1 : 0
  name              = "/aws/lengeas/${var.environment}/simulation"
  retention_in_days = 30
  tags              = var.tags
}

resource "aws_ecs_task_definition" "simulation" {
  count                    = var.enabled ? 1 : 0
  family                   = "lengeas-${var.environment}-celery-worker-simulation"
  requires_compatibilities = ["EC2"]
  network_mode             = "awsvpc"
  cpu                      = var.cpu
  memory                   = var.memory
  task_role_arn            = var.task_role_arn
  execution_role_arn       = var.execution_role_arn
  container_definitions = jsonencode([{
    name                   = "celery-worker-simulation"
    image                  = var.image
    essential              = true
    user                   = "10001"
    readonlyRootFilesystem = true
    linuxParameters        = { initProcessEnabled = true }
    command = [
      "celery",
      "-A",
      "apps.workers.celery_app:celery_app",
      "worker",
      "-Q",
      "simulation",
      "--concurrency=2",
      "--loglevel=INFO"
    ]
    environment = [
      { name = "LENGEAS_SIMULATION_QUEUE", value = "simulation" },
      { name = "LENGEAS_SIMULATION_CHECKPOINT_TTL_DAYS", value = tostring(var.checkpoint_ttl_days) }
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-region        = var.region
        awslogs-group         = aws_cloudwatch_log_group.simulation[0].name
        awslogs-stream-prefix = "simulation"
      }
    }
  }])
  tags = var.tags
}

resource "aws_ecs_service" "simulation" {
  count                  = var.enabled ? 1 : 0
  name                   = "lengeas-${var.environment}-celery-worker-simulation"
  cluster                = var.cluster_name
  task_definition        = aws_ecs_task_definition.simulation[0].arn
  desired_count          = var.desired_count
  enable_execute_command = true
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  capacity_provider_strategy {
    capacity_provider = var.capacity_provider
    weight            = 1
    base              = 1
  }
  network_configuration {
    subnets          = tolist(var.subnet_ids)
    security_groups  = tolist(var.security_group_ids)
    assign_public_ip = false
  }
  lifecycle {
    ignore_changes = [desired_count]
  }
  tags = var.tags
}
