variable "enabled" {
  description = "Create persistent simulation resources only after the Phase 02 owner gate."
  type        = bool
  default     = false
}

variable "environment" {
  description = "Logical environment name."
  type        = string
}

variable "region" {
  description = "Primary region for this module."
  type        = string
  default     = "eu-central-1"
}

variable "controls" {
  description = "Reviewed control assertions attached to the module contract."
  type        = set(string)
  default     = []
}

variable "tags" {
  description = "Required ownership and cost allocation tags."
  type        = map(string)
  default = {
    Project    = "LenGeas"
    Phase      = "11"
    ManagedBy  = "Terraform"
    OwnerRole  = "simulation_owner"
    CostCenter = "platform"
    DataClass  = "platform"
  }
}

variable "cluster_name" {
  type    = string
  default = ""
  validation {
    condition     = !var.enabled || var.cluster_name != ""
    error_message = "cluster_name is required when simulation is enabled."
  }
}

variable "capacity_provider" {
  type    = string
  default = "simulation"
  validation {
    condition     = var.capacity_provider == "simulation"
    error_message = "Simulation workers must run on the dedicated simulation capacity provider."
  }
}

variable "image" {
  description = "Immutable ECR image digest; no mutable tag is accepted."
  type        = string
  default     = ""
  validation {
    condition     = !var.enabled || can(regex("@sha256:[0-9a-f]{64}$", var.image))
    error_message = "Enabled simulation workers require an immutable image digest."
  }
}

variable "subnet_ids" {
  type    = set(string)
  default = []
  validation {
    condition     = !var.enabled || length(var.subnet_ids) >= 3
    error_message = "Enabled simulation workers require private subnets in three AZs."
  }
}

variable "security_group_ids" {
  type    = set(string)
  default = []
  validation {
    condition     = !var.enabled || length(var.security_group_ids) >= 1
    error_message = "Enabled simulation workers require an ECS security group ID."
  }
}

variable "task_role_arn" {
  type    = string
  default = ""
  validation {
    condition     = !var.enabled || var.task_role_arn != ""
    error_message = "task_role_arn is required when simulation is enabled."
  }
}

variable "execution_role_arn" {
  type    = string
  default = ""
  validation {
    condition     = !var.enabled || var.execution_role_arn != ""
    error_message = "execution_role_arn is required when simulation is enabled."
  }
}

variable "desired_count" {
  type    = number
  default = 1
  validation {
    condition     = var.desired_count >= 0
    error_message = "desired_count must be non-negative."
  }
}

variable "cpu" {
  type    = string
  default = "2048"
}

variable "memory" {
  type    = string
  default = "4096"
}

variable "checkpoint_ttl_days" {
  type    = number
  default = 30
  validation {
    condition     = var.checkpoint_ttl_days >= 1 && var.checkpoint_ttl_days <= 365
    error_message = "checkpoint_ttl_days must be between 1 and 365."
  }
}

variable "runbook" {
  type    = string
  default = "docs/runbooks/simulation-runs.md"
}
