variable "project" {
  description = "Name prefix for every resource"
  type        = string
  default     = "ipcc-rag"
}

variable "region" {
  description = "AWS region"
  type        = string
  default     = "eu-central-1"
}

variable "github_repository" {
  description = "owner/repo allowed to deploy through GitHub OIDC (e.g. octocat/IPCC_RAG)"
  type        = string
  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must look like owner/repo."
  }
}

variable "create_github_oidc_provider" {
  description = "false if the account already has the token.actions.githubusercontent.com OIDC provider"
  type        = bool
  default     = true
}

variable "availability_zone" {
  description = "Single AZ for the instance and its data volume (eu-central-1c had the lowest t4g spot prices)"
  type        = string
  default     = "eu-central-1c"
}

variable "instance_types" {
  description = "Spot instance types, in order of preference (Graviton: images are built for arm64)"
  type        = list(string)
  default     = ["t4g.medium"]
}

variable "initial_desired_capacity" {
  description = "Instances when the group is created (0: create everything, start no instance yet). Afterwards start/stop with `aws autoscaling set-desired-capacity`; Terraform ignores later changes."
  type        = number
  default     = 1
}

variable "root_volume_gb" {
  description = "Root disk: OS, 2 GB swap, docker images (backend about 3.5 GB; a release is pulled before the previous one is pruned)"
  type        = number
  default     = 16
}

variable "data_volume_gb" {
  description = "Data disk kept across instance replacements: Postgres, Redis, figure images (0.75 GB today; gp3 can grow later, never shrink)"
  type        = number
  default     = 4
}

variable "compose_version" {
  description = "Docker Compose plugin release installed on the host"
  type        = string
  default     = "v5.8.1"
}

variable "alert_email" {
  description = "Email for the monthly budget alerts (empty: no budget)"
  type        = string
  default     = ""
  sensitive   = true # kept out of plan output (public Actions logs)
}

variable "monthly_budget_usd" {
  description = "Monthly budget in USD, before credits (alerts at 80% actual and 100% forecast)"
  type        = number
  default     = 15
}
