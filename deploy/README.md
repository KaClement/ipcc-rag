# Deploying to AWS

One spot instance (m7i-flex.large, 8 GB, eu-central-1b; sized to host a second app later) runs the whole stack with docker compose: nginx +
web app on port 80, the API, Postgres and Redis. Images are built by GitHub Actions and stored in ECR.
Expected cost: about **$40-45/month** (spot m7i-flex.large ~$34-39, 20 GB of disk ~$1.90, Elastic IP $3.65,
ECR under $1), before the Anthropic API. The account is on the AWS **free plan**, which only launches Free
Tier eligible instance types; m7i-flex.large and c7i-flex.large are the eligible ones with the 4 GB or more
that the stack needs (the API keeps the e5-large embedding model in memory, about 1.3 GB). On a paid plan,
a t4g.medium spot instance (arm64) would cost about $20/month: set `architecture = "arm64"`,
`instance_types = ["t4g.medium"]` and build `linux/arm64` images.
When the free plan ends (credits used up, or 6 months after sign-up) AWS suspends the account.

```
merge to main ─► ci.yml (tests, scans) ─► build x86_64 images ─► Trivy ─► push to ECR ─► SSM: deploy.sh <tag>
                                                                                      (rollback if unhealthy)
```

| Path | Role |
|---|---|
| `infra/bootstrap/` | one-off: S3 bucket for the Terraform state |
| `infra/` | ECR, S3 bucket, secrets (SSM), GitHub OIDC roles, spot instance (auto scaling group of 1), data volume, Elastic IP, budget |
| `deploy/compose.prod.yml` | the production stack (memory sized for 4 GB) |
| `deploy/deploy.sh` | runs on the host: secrets → `.env`, pull, first-time data load, start, health check, rollback |
| `deploy/edge/` | the host's shared Caddy (Compose project `edge`, `/opt/edge`): the only container publishing 80/443, one site file per app in `/opt/edge/sites/` |
| `deploy/ipcc.caddy` | this app's site (`ipcc-frontend:8080` on the `edge` network), written to `/opt/edge/sites/ipcc.caddy` |

**Shared host.** A second app, RCnum (repository RCnum-GrahRAG, `rcnum.clement-app.duckdns.org`), runs on the
same instance with its own containers, images, secrets, bucket, Terraform and workflow. It only adds
`/opt/edge/sites/rcnum.caddy` and its own policy on the instance role; this repository's deploy installs and
starts the shared Caddy, and its boot script redeploys the apps in `hosted_apps` after this one. Bedrock's
10 calls/min for Haiku 4.5 are shared: RCnum takes at most 6.
| `scripts/seed_aws.sh` | uploads the local database dump and figures to S3 (restored on an empty data volume) |

## First setup (once)

Needs: Terraform ≥ 1.9, the AWS CLI logged in with an admin profile, the repository pushed to GitHub.
With `aws login` profiles (`login_session` in `~/.aws/config`), Terraform's S3 backend cannot read the
session: export temporary credentials in the shell first.
```bash
eval "$(aws configure export-credentials --profile default --format env)"; export AWS_REGION=eu-central-1
```

1. **State bucket**
   ```bash
   terraform -chdir=infra/bootstrap init && terraform -chdir=infra/bootstrap apply
   ```
2. **Infrastructure**
   ```bash
   cp infra/terraform.tfvars.example infra/terraform.tfvars      # set github_repository, github_oidc_sub_prefix, alert_email
   terraform -chdir=infra init -backend-config="bucket=$(terraform -chdir=infra/bootstrap output -raw state_bucket)" \
                               -backend-config="region=eu-central-1"
   terraform -chdir=infra apply -var initial_desired_capacity=0    # everything except a running instance
   ```
   If the account already has a GitHub OIDC provider, add `create_github_oidc_provider = false`.
3. **Claude model.** Default: Claude Haiku 4.5 on Amazon Bedrock (`llm_provider` / `agent_model` in
   `infra/variables.tf`), called with the instance role, so no key is needed. The account must have submitted
   the Anthropic use-case form in the Bedrock console once. To use the Anthropic API instead, set
   `llm_provider = "anthropic"` and `agent_model = "claude-haiku-5-5"` and store the key (typed at a prompt, so
   it stays out of the shell history and the Terraform state):
   ```bash
   read -rs KEY && aws ssm put-parameter --region eu-central-1 --name /ipcc-rag/anthropic_api_key \
     --type SecureString --overwrite --value "$KEY"; unset KEY
   ```
4. **Corpus seed** (local stack running)
   ```bash
   BUCKET=$(terraform -chdir=infra output -raw bucket) scripts/seed_aws.sh
   ```
5. **GitHub settings**
   - *Settings → Environments → New environment* `production`; *Deployment branches*: `main` only.
   - *Settings → Secrets and variables → Actions → Variables*: the values of
     `terraform -chdir=infra output github_variables`, plus `TF_STATE_BUCKET` (the bootstrap bucket);
     under *Secrets*, `ALERT_EMAIL` (a secret, because Actions logs of a public repository are public).
   - *Settings → Branches*: protect `main` (pull request required; required checks `backend`, `frontend`,
     `config`, `secrets`, `images`).
   - *Settings → Actions → General*: "Require approval for all outside collaborators" for fork pull requests.
6. **Start the instance**
   ```bash
   aws autoscaling set-desired-capacity --auto-scaling-group-name ipcc-rag --desired-capacity 1
   ```
   Its first boot (about 3 minutes) installs Docker and mounts the data volume, then waits for a release.
7. **First deploy**: merge to `main`, or run the `deploy` workflow by hand. The app is at
   `terraform -chdir=infra output -raw url`. The first boot of the instance installs Docker and waits for
   this deploy; the first deploy also restores the database (a few minutes).

## Operations

| Task | How |
|---|---|
| Shell on the host (no SSH) | `aws ssm start-session --target <instance-id>` (needs the Session Manager plugin) |
| Logs | on the host: `cd /opt/ipcc && sudo docker compose -f compose.prod.yml logs -f backend`; boot: `/var/log/ipcc-bootstrap.log` |
| Roll back | on the host: `sudo bash /opt/ipcc/deploy.sh <older tag>` (the last 5 images are kept in ECR) |
| Stop paying for the instance | `aws autoscaling set-desired-capacity --auto-scaling-group-name ipcc-rag --desired-capacity 0` (data volume, Elastic IP (~$3.65/month) and images remain); `1` to start again, which redeploys the current release |
| Spot interruption | automatic: the group launches a replacement, which reattaches the data volume and Elastic IP and redeploys (a few minutes of downtime) |
| Reload the corpus | reload locally, run `scripts/seed_aws.sh`, then on the host stop the stack, empty `/data/pg`, and run `deploy.sh <current tag>` |
| Remove everything | `terraform -chdir=infra destroy` (also deletes the data volume and the bucket must be emptied first) |

The weekly `rebuild` workflow rebuilds the images without cache (base image security patches) and deploys them.
