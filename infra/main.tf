# Resources are added in phase 6, after the hosting design is agreed. Candidates (lowest cost first):
#   - ECR repositories for the backend and frontend images (+ lifecycle policy: keep the last 10)
#   - IAM role assumable by GitHub Actions through OIDC (no long-lived keys)
#   - one Graviton EC2 instance running docker compose (Postgres + API + web + monitoring), or RDS
#   - S3 bucket for figure images (served through CloudFront)
#   - budget alarm
