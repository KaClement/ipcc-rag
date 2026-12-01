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
  description = "owner/repo allowed to deploy through GitHub OIDC"
  type        = string
  default     = ""
}
