# --- GitHub Actions through OIDC (no stored AWS keys) ---------------------------------------------------
# Only workflow runs in this repository's "production" environment can assume the roles (and, for the
# infra plan, pull requests opened from branches of this repository: pull requests from forks never get
# an OIDC token). Restrict the environment to the main branch in the repository settings.
resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_github_oidc_provider ? 1 : 0
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_openid_connect_provider" "github" {
  count = var.create_github_oidc_provider ? 0 : 1
  url   = "https://token.actions.githubusercontent.com"
}

locals {
  github_oidc_arn = var.create_github_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : data.aws_iam_openid_connect_provider.github[0].arn
  github_sub      = var.github_oidc_sub_prefix != "" ? var.github_oidc_sub_prefix : "repo:${var.github_repository}"
  github_subjects = {
    deploy = ["${local.github_sub}:environment:production"]
    infra  = ["${local.github_sub}:environment:production", "${local.github_sub}:pull_request"]
  }
}

data "aws_iam_policy_document" "github_trust" {
  for_each = local.github_subjects
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.github_oidc_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = each.value
    }
  }
}

# Deploy: push the two images, upload the deploy bundle, run the deploy script on the instance.
resource "aws_iam_role" "deploy" {
  name               = "${var.project}-github-deploy"
  assume_role_policy = data.aws_iam_policy_document.github_trust["deploy"].json
}

data "aws_iam_policy_document" "deploy" {
  statement {
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    actions = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:CompleteLayerUpload",
      "ecr:DescribeImages", "ecr:GetDownloadUrlForLayer", "ecr:InitiateLayerUpload", "ecr:PutImage",
    "ecr:UploadLayerPart"]
    resources = [for r in aws_ecr_repository.app : r.arn]
  }
  statement {
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.data.arn}/deploy/*"]
  }
  statement {
    actions   = ["ssm:SendCommand"]
    resources = ["arn:aws:ssm:${var.region}::document/AWS-RunShellScript"]
  }
  statement {
    actions   = ["ssm:SendCommand"]
    resources = ["arn:aws:ec2:${var.region}:${local.account_id}:instance/*"]
    condition {
      test     = "StringEquals"
      variable = "ssm:resourceTag/Project"
      values   = [var.project]
    }
  }
  statement {
    actions   = ["ssm:GetCommandInvocation", "ec2:DescribeInstances"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "deploy" {
  name   = "deploy"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy.json
}

# Infra: terraform plan on pull requests, apply on merge. PowerUserAccess covers everything except IAM;
# IAM is limited to this project's roles, policies and instance profiles, plus the OIDC provider.
resource "aws_iam_role" "infra" {
  name               = "${var.project}-github-infra"
  assume_role_policy = data.aws_iam_policy_document.github_trust["infra"].json
}

resource "aws_iam_role_policy_attachment" "infra_power_user" {
  role       = aws_iam_role.infra.name
  policy_arn = "arn:aws:iam::aws:policy/PowerUserAccess"
}

data "aws_iam_policy_document" "infra_iam" {
  statement {
    actions = ["iam:*"]
    resources = [
      "arn:aws:iam::${local.account_id}:role/${var.project}-*",
      "arn:aws:iam::${local.account_id}:policy/${var.project}-*",
      "arn:aws:iam::${local.account_id}:instance-profile/${var.project}-*",
      local.github_oidc_arn,
    ]
  }
  statement {
    actions   = ["iam:Get*", "iam:List*"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "infra_iam" {
  name   = "iam"
  role   = aws_iam_role.infra.id
  policy = data.aws_iam_policy_document.infra_iam.json
}

# --- the instance ---------------------------------------------------------------------------------------
# SSM agent (Run Command, Session Manager: no SSH), pull from ECR, read its secrets and the bucket, attach
# its data volume and Elastic IP at boot.
data "aws_iam_policy_document" "ec2_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "instance" {
  name               = "${var.project}-instance"
  assume_role_policy = data.aws_iam_policy_document.ec2_trust.json
}

resource "aws_iam_role_policy_attachment" "instance" {
  for_each = toset([
    "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
    "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly",
  ])
  role       = aws_iam_role.instance.name
  policy_arn = each.value
}

locals {
  # "eu.anthropic.claude-haiku-4-5-..." -> "anthropic.claude-haiku-4-5-..."
  bedrock_model = replace(var.agent_model, "/^(eu|us|apac|global)\\./", "")
}

data "aws_iam_policy_document" "instance" {
  statement {
    actions = ["ssm:GetParametersByPath", "ssm:GetParameters", "ssm:GetParameter"]
    resources = [
      "arn:aws:ssm:${var.region}:${local.account_id}:parameter${local.param_prefix}",
      "arn:aws:ssm:${var.region}:${local.account_id}:parameter${local.param_prefix}/*",
    ]
  }
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.data.arn]
  }
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.data.arn}/seed/*", "${aws_s3_bucket.data.arn}/deploy/*"]
  }
  statement {
    actions   = ["ec2:AttachVolume"]
    resources = [aws_ebs_volume.data.arn, "arn:aws:ec2:${var.region}:${local.account_id}:instance/*"]
  }
  statement {
    actions   = ["ec2:AssociateAddress"]
    resources = ["arn:aws:ec2:${var.region}:${local.account_id}:elastic-ip/${aws_eip.app.allocation_id}", "arn:aws:ec2:${var.region}:${local.account_id}:instance/*"]
  }
  # Claude on Bedrock: the configured model only, through its inference profile (which routes the call to
  # one of several regions, hence the region wildcard on the underlying model)
  dynamic "statement" {
    for_each = var.llm_provider == "bedrock" ? [local.bedrock_model] : []
    content {
      actions = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
      resources = [
        "arn:aws:bedrock:${var.region}:${local.account_id}:inference-profile/${var.agent_model}",
        "arn:aws:bedrock:*::foundation-model/${statement.value}",
      ]
    }
  }
  statement {
    actions   = ["ec2:DescribeVolumes", "ec2:DescribeAddresses"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "instance" {
  name   = "runtime"
  role   = aws_iam_role.instance.id
  policy = data.aws_iam_policy_document.instance.json
}

resource "aws_iam_instance_profile" "instance" {
  name = "${var.project}-instance"
  role = aws_iam_role.instance.name
}
