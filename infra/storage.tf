# Private bucket:
#   seed/ipcc.dump, seed/figures/   corpus loaded on the first deploy to an empty data volume (scripts/seed_aws.sh)
#   deploy/bundles/<tag>/           compose file + deploy script of each release (uploaded by the deploy workflow)
#   deploy/current                  tag of the release in service (read when a new instance boots)
resource "aws_s3_bucket" "data" {
  bucket = local.bucket
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = aws_s3_bucket.data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Runtime secrets, read by the host at each deploy and written to a root-only .env. Generated passwords
# live in the (private, encrypted) Terraform state; the Anthropic key never does: Terraform creates the
# parameter with a placeholder and ignores its value, which is set by hand (see deploy/README.md).
resource "random_password" "secret" {
  for_each = toset(["postgres_password", "redis_password", "agent_db_password", "admin_token"])
  length   = 32
  special  = false # used inside URLs and a dotenv file
}

resource "aws_ssm_parameter" "secret" {
  for_each = random_password.secret
  name     = "${local.param_prefix}/${each.key}"
  type     = "SecureString"
  value    = each.value.result
}

# Public hostname served by Caddy (":80" = plain HTTP on the IP, no domain yet). Not a secret.
resource "aws_ssm_parameter" "site_address" {
  name  = "${local.param_prefix}/site_address"
  type  = "String"
  value = var.site_address
}

# Which model the API calls, and where (written to .env as LLM_PROVIDER / AGENT_MODEL). Not secrets.
resource "aws_ssm_parameter" "llm" {
  for_each = { llm_provider = var.llm_provider, agent_model = var.agent_model }
  name     = "${local.param_prefix}/${each.key}"
  type     = "String"
  value    = each.value
}

# Only read with llm_provider = "anthropic"
resource "aws_ssm_parameter" "anthropic_api_key" {
  name  = "${local.param_prefix}/anthropic_api_key"
  type  = "SecureString"
  value = "set-me"
  lifecycle {
    ignore_changes = [value]
  }
}
