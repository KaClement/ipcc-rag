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

variable "github_oidc_sub_prefix" {
  description = <<-EOT
    Subject prefix of the repository's GitHub OIDC tokens. Empty: the legacy name-only form "repo:owner/repo".
    Repositories with immutable subjects use "repo:owner@<owner id>/repo@<repository id>" (safer: a deleted and
    re-created repository with the same name does not match). Check with:
      gh api repos/OWNER/REPO/actions/oidc/customization/sub
  EOT
  type        = string
  default     = ""
}

variable "create_github_oidc_provider" {
  description = "false if the account already has the token.actions.githubusercontent.com OIDC provider"
  type        = bool
  default     = true
}

variable "availability_zone" {
  description = "Single AZ for the instance and its data volume (m7i-flex.large spot capacity confirmed in 1a and 1b)"
  type        = string
  default     = "eu-central-1b"
}

variable "instance_types" {
  description = "Spot instance types. The account is on the AWS free plan, which only launches Free Tier eligible types; m7i-flex.large is the only one with 8 GB, room for this app and a second one. No 4 GB fallback (c7i-flex.large): two apps would not fit. Types must match var.architecture."
  type        = list(string)
  default     = ["m7i-flex.large"]
}

variable "architecture" {
  description = "CPU architecture of the instance types and images: x86_64 or arm64 (the deploy workflow builds linux/amd64)"
  type        = string
  default     = "x86_64"
  validation {
    condition     = contains(["x86_64", "arm64"], var.architecture)
    error_message = "architecture must be x86_64 or arm64."
  }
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

variable "hosted_apps" {
  description = "Other apps on this host, redeployed after this one when a new instance boots. Each one keeps its release in s3://<app>-<account id>/deploy/ and gives the instance role read access to that bucket (its own Terraform)."
  type        = list(string)
  default     = ["rcnum"]
}

variable "llm_provider" {
  description = "Where Claude runs: \"bedrock\" (instance role, no API key) or \"anthropic\" (SSM anthropic_api_key)"
  type        = string
  default     = "bedrock"
  validation {
    condition     = contains(["bedrock", "anthropic"], var.llm_provider)
    error_message = "llm_provider must be \"bedrock\" or \"anthropic\"."
  }
}

variable "agent_model" {
  description = "Model id for the agent and the topic check: a Bedrock inference profile id, or a Claude API id with llm_provider = anthropic"
  type        = string
  # EU cross-region profile (Claude Haiku 5.5 is not available to this account on Bedrock)
  default = "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
}

variable "site_address" {
  description = "Hostname of the app for HTTPS, e.g. \"ipcc.example.dev\" (its DNS A record must point to the Elastic IP); \":80\" = plain HTTP, no domain"
  type        = string
  default     = "ipcc.clement-app.duckdns.org" # DuckDNS name, A record -> the Elastic IP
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
  default     = 50
}
