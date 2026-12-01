# IPCC RAG on AWS (eu-central-1), lowest cost that stays robust:
#   registry.tf  ECR repositories for the backend and frontend images
#   storage.tf   S3 bucket (corpus seed, deploy bundles) + secrets in SSM Parameter Store
#   iam.tf       GitHub OIDC roles (deploy, infra) and the instance role
#   compute.tf   one spot instance (free-plan eligible type) in an auto scaling group of 1, a data volume, an Elastic IP
#   budget.tf    monthly budget alert
data "aws_caller_identity" "me" {}

data "aws_vpc" "default" {
  default = true
}

data "aws_subnet" "app" {
  vpc_id            = data.aws_vpc.default.id
  availability_zone = var.availability_zone
  default_for_az    = true
}

# Latest Amazon Linux 2023 for the instance architecture; read at apply time, so a new apply picks up a
# patched AMI for the next instance the group launches.
data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-${var.architecture}"
}

locals {
  account_id   = data.aws_caller_identity.me.account_id
  registry     = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com"
  bucket       = "${var.project}-${local.account_id}"
  param_prefix = "/${var.project}"
  services     = ["backend", "frontend"]
}
