output "url" {
  description = "The web app"
  value       = "http://${aws_eip.app.public_ip}"
}

output "bucket" {
  description = "Seed and deploy bucket (scripts/seed_aws.sh, repository variable AWS_BUCKET)"
  value       = aws_s3_bucket.data.id
}

output "ecr_repositories" {
  value = { for k, r in aws_ecr_repository.app : k => r.repository_url }
}

output "autoscaling_group" {
  description = "Set its desired capacity to 0 / 1 to stop / start the instance"
  value       = aws_autoscaling_group.app.name
}

output "github_variables" {
  description = "Repository variables to set in GitHub (Settings > Secrets and variables > Actions > Variables)"
  value = {
    AWS_REGION          = var.region
    AWS_DEPLOY_ROLE_ARN = aws_iam_role.deploy.arn
    AWS_INFRA_ROLE_ARN  = aws_iam_role.infra.arn
    AWS_BUCKET          = aws_s3_bucket.data.id
  }
}
