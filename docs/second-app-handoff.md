# Handoff: hosting a second app on the ipcc-rag EC2 instance

For a coding agent asked to deploy another web app on the same server as AR6 Explorer (this repository).
It describes the host as it is on 2026-12-01, the constraints that are not visible in the code, a recommended
design, and the problems already met while deploying this app. Read the whole file before changing anything
on AWS.

## 1. Ground rules

- **Ask the owner before anything destructive or hard to reverse:** terminating or replacing the instance,
  deleting volumes, buckets or ECR images, changing DNS, rotating secrets. Replacing the instance was refused
  once as destructive; it needs the owner's explicit go-ahead.
- **The AWS account stays on the free plan** (the owner's decision). Only Free Tier eligible instance types can
  launch: other types fail with "not eligible for Free Tier". Of the eligible ones, only `m7i-flex.large`
  (8 GB) and `c7i-flex.large` (4 GB) have enough memory; both are x86_64. Build images for `linux/amd64`.
- **The free plan ends by 2027-05-23** (sooner if the remaining credits, about $119 on 2026-12-01, run out),
  and AWS then suspends the account. Don't build anything that assumes a longer life without saying so.
- **Never print, log or commit secrets.** Secrets live in SSM Parameter Store and reach containers through a
  root-only `.env` written at deploy time.
- **Production deploys only through GitHub Actions** (push to `main`). Don't hand-edit files on the host,
  except for a one-off fix that you then commit.
- Commit or push only when the owner asks.

## 2. The host today

| Item | Value |
|---|---|
| Region / zone | eu-central-1 (Frankfurt), eu-central-1b |
| Instance | one **spot** instance in Auto Scaling group `ipcc-rag` (min 0, max 1, desired 1), tag `Project=ipcc-rag` |
| Type | **c7i-flex.large: 2 vCPU, 3.8 GB RAM** + 2 GB swap. Terraform now allows only `m7i-flex.large` (8 GB), but the running instance predates that change (see §4) |
| OS | Amazon Linux 2023, Docker + Compose plugin, set up by `infra/user_data.sh.tftpl` |
| Access | no SSH, no open admin ports. Use SSM Run Command or Session Manager. Inbound: 80/tcp, 443/tcp, 443/udp only |
| Public IP | an Elastic IP, associated by the instance itself at boot |
| DNS | DuckDNS: `clement-app.duckdns.org` → the Elastic IP. AR6 Explorer is served at `ipcc.clement-app.duckdns.org`. DuckDNS resolves any subdomain of `clement-app.duckdns.org` to the same IP, so `app2.clement-app.duckdns.org` needs no DNS change (check with `dig +short`). The IP is static, so the DuckDNS token is not needed by anything |
| Root disk | 16 GB, 52% used (images and Docker layers) |
| Data volume | separate EBS volume, **4 GB**, mounted at `/data`, 27% used, reattached when a spot replacement boots. Holds `/data/pg`, `/data/redis`, `/data/figures`, `/data/caddy` (TLS certificates) |
| Memory in use | about 1.2 GB used, 2.2 GB available. Backend 720 MB (e5-large embedding model), Postgres 190 MB, Redis, nginx and Caddy under 20 MB each |
| Metadata | IMDSv2 required, **hop limit 2**, so containers can use the instance role. AR6 Explorer needs this to call Bedrock. Anything in a container on this host can therefore get the instance role's credentials: keep that role narrow |

### Containers (Compose project `ipcc`, network `ipcc_default`)

| Service | Image | Role |
|---|---|---|
| caddy | `caddy:2.11-alpine` | **the only container publishing ports** (80, 443, 443/udp). Automatic HTTPS (Let's Encrypt), HSTS. Site address from `SITE_ADDRESS`, then `reverse_proxy frontend:8080`. Certificates in `/data/caddy` |
| frontend | ECR `ipcc-rag-frontend` | nginx-unprivileged 1.31: React app, `/api` proxy, rate limits (10 questions per minute per client), Content Security Policy |
| backend | ECR `ipcc-rag-backend` | FastAPI, Claude agent via Amazon Bedrock |
| ipcc-pg | `pgvector/pgvector:pg16` | Postgres, data in `/data/pg` |
| ipcc-redis | `redis:8` | cache, password protected, `/data/redis` |

Everything is defined in `deploy/compose.prod.yml`, `deploy/Caddyfile` and `deploy/deploy.sh`. They live in
`/opt/ipcc` on the host.

### How a release reaches the host

1. **Build:** `.github/workflows/deploy.yml` builds the images, scans them with Trivy (`--scanners vuln`) and
   pushes them to ECR with immutable tags `<sha>-<run_id>`.
2. **Bundle:** it uploads `compose.prod.yml`, `deploy.sh` and the `Caddyfile` to
   `s3://ipcc-rag-<account-id>/deploy/bundles/<tag>/`.
3. **Roll out:** it runs `deploy.sh <tag>` on the instance found by tag `Project=ipcc-rag`, through SSM Run
   Command.
4. **On the host, `deploy.sh`:**
   - writes every `/ipcc-rag/*` SSM parameter to `/opt/ipcc/.env` (umask 077, root only);
   - logs in to ECR, pulls the images, and starts Postgres and Redis;
   - restores the corpus seed from S3 if the database is empty;
   - starts the backend, frontend and Caddy;
   - checks `https://$SITE/health` through Caddy, and rolls back to the previous tag if the release is
     unhealthy.
5. **Record:** it writes `s3://…/deploy/current`. A replacement spot instance reads it at boot (user data) and
   redeploys that release automatically.

### AWS resources (Terraform in `infra/`, state in S3 bucket `ipcc-rag-tfstate-<account-id>`)

- **IAM roles:**
  - `ipcc-rag-github-deploy` and `ipcc-rag-github-infra`: GitHub OIDC with *immutable* subjects. The trust
    condition uses `repo:<owner>@<owner_id>/<repo>@<repo_id>`, built from `github_oidc_sub_prefix`.
  - `ipcc-rag-instance`, the instance role:
    - AWS managed policies `AmazonSSMManagedInstanceCore` and `AmazonEC2ContainerRegistryReadOnly` (pull from
      **any** ECR repo in the account);
    - plus an inline policy: SSM parameters under `/ipcc-rag/*`, the `ipcc-rag-<account-id>` bucket
      (`seed/*`, `deploy/*`), attach its volume and Elastic IP, and Bedrock `InvokeModel` on one model
      (`eu.anthropic.claude-haiku-4-5-20251001-v1:0`).
- **Deploy role scope:** `ssm:SendCommand` only on instances tagged `Project=ipcc-rag`; ECR push only to the two
  `ipcc-rag-*` repositories; S3 `PutObject` only under `deploy/*`.
- **Budget:** monthly alert at $50 (credits excluded), emailed to the owner.

## 3. Recommended design for the second app

Goal: both apps behind one Caddy on ports 80/443, each with its own hostname, containers, secrets, images and
deploy pipeline, and neither able to break the other.

### 3.1 Move Caddy into a shared "edge" stack (one-time change in this repo)

Two Caddy containers cannot both bind 80/443, so Caddy has to serve both apps. Avoid putting app2's site in
`ipcc`'s Caddyfile, which would couple the two deploys. Instead:

- Create a Compose project `edge` in `/opt/edge` that runs only Caddy:
  - it publishes 80/443/443-udp and mounts `/data/caddy:/data`, the **same path**, so the existing
    certificates are kept;
  - it is attached to an external Docker network `edge`.
- Its Caddyfile imports one file per app:

  ```
  {
  	email <optional>
  }
  import /opt/edge/sites/*.caddy
  ```

  - `/opt/edge/sites/ipcc.caddy`: today's site block (`ipcc.clement-app.duckdns.org { … reverse_proxy ipcc-frontend:8080 }`).
  - `/opt/edge/sites/app2.caddy`: `app2.clement-app.duckdns.org { … reverse_proxy app2-web:<port> }`.
- In `deploy/compose.prod.yml`:
  - remove the `caddy` service;
  - attach `frontend` to the external `edge` network with a unique alias (`ipcc-frontend`), keeping its
    default network for the backend.
- Each app's deploy script:
  1. writes its own `sites/<app>.caddy`;
  2. runs `docker network create edge || true`;
  3. starts the `edge` project if it is not running;
  4. reloads Caddy (`docker exec edge-caddy-1 caddy reload --config /etc/caddy/Caddyfile`).
- Update `deploy/deploy.sh`'s health check (it reaches the site through Caddy over HTTPS, which still works)
  and user data (a fresh instance must bring up `edge` too).
- **Cutover:** AR6 Explorer goes down for less than a minute while the old Caddy stops and the edge one
  starts. Tell the owner first.

Simpler alternative: run app2 as extra services inside the `ipcc` Compose project. It's faster, but every
deploy of either app recreates the shared stack. Avoid it unless the owner asks for the quickest option.

### 3.2 Resources for app2 (its own repo and Terraform, or a module here)

| Need | Recommended |
|---|---|
| Images | ECR repos `app2-*`, immutable tags, keep the last 3 images (copy `infra/registry.tf`). The instance can already pull them (ECR read-only policy) |
| Secrets | SSM `/app2/*` SecureStrings. **Add read access for `/app2/*` to the instance role** (`ipcc-rag-instance`) with an `aws_iam_role_policy` that references the role by name. Don't widen `/ipcc-rag/*` |
| Bundles and data | prefix `app2/` in the existing bucket, or a bucket `app2-<account-id>`, with read access for the instance role |
| Host files | `/opt/app2` for compose and `.env` (root only, written with umask 077); `/data/app2` for persistent data. Remember the data volume is 4 GB in total |
| CI | GitHub Actions with its own OIDC role (immutable subject, like `infra/iam.tf`). `ssm:SendCommand` must target the instance: either tag-based on `Project=ipcc-rag`, or ask the owner to add a second tag such as `Host=shared` and use that |
| Containers | non-root, `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, **no published ports**, memory limits (`mem_limit`) so app2 cannot starve AR6 Explorer |
| Model access, if any | Bedrock through the instance role: add only the model ARNs app2 needs. Account quota: 10 requests per minute for Claude Haiku 4.5, shared by both apps |

## 4. Capacity: decide with the owner first

About 2.2 GB of RAM is free today, and AR6 Explorer needs about 1.2 GB steady with peaks during answers. That
is enough for a light app2 (a static site, or a small API without large models). For anything heavier, the
instance has to move to `m7i-flex.large` (8 GB) first:

- **Terraform already allows only that type.** The running c7i-flex.large is replaced by terminating it inside
  the Auto Scaling group while keeping desired capacity at 1 (`aws autoscaling
  terminate-instance-in-auto-scaling-group --no-should-decrement-desired-capacity`).
- **The replacement boots on its own,** reattaches `/data` and the Elastic IP, and redeploys `deploy/current`.
  AR6 Explorer is down for about 10 minutes.
- **Destructive:** this needs the owner's explicit approval.

Also check disk: the root volume (16 GB) holds every image layer, and the data volume is 4 GB. Grow either in
`infra/variables.tf` (`root_volume_gb`, `data_volume_gb`) if app2 has large images or data. Growing an EBS
volume is online. Shrinking is impossible: it means replacing the volume.

## 5. Problems already met (avoid repeating them)

| Symptom | Cause | Fix |
|---|---|---|
| Instance not launched: `UnfulfillableCapacity` / not eligible | free plan, type not Free Tier eligible | use `m7i-flex.large` or `c7i-flex.large` |
| GitHub Actions: `Not authorized to perform sts:AssumeRoleWithWebIdentity` | the repo uses immutable OIDC subjects | trust `repo:<owner>@<owner_id>/<repo>@<repo_id>:…` |
| Terraform S3 backend cannot read `aws login` credentials | `login_session` profiles | `eval "$(aws configure export-credentials --profile default --format env)"` first |
| Files synced from S3 are unreadable by the app (`Permission denied`) | `deploy.sh` sets `umask 077` for `.env`; later files inherit it | `chmod -R a+rX` on data meant for containers, or reset the umask after writing `.env` |
| Container cannot get AWS credentials | IMDS hop limit 1 | already 2 on this host and in the launch template |
| Bedrock `AccessDenied: model not available for this account` | the newest models are not open to this account | Claude Haiku 4.5 works; test with a tiny `InvokeModel` first |
| Bedrock rejects `output_config.effort` or `temperature` | not supported for Haiku 4.5 / removed from the API | send neither |
| Bedrock `429 Too many requests` | 10 requests per minute quota | retries with backoff; ask the owner before requesting a quota increase |
| Redis vector search: `KeyError: slice(…)` | redis-py 8 uses RESP3: `FT.SEARCH` returns a dict | parse both reply shapes (see `backend/ipcc_rag/cache.py`) |
| Trivy fails on base images | outdated OS packages; pip's own vendored packages | patched bases (`apk upgrade` / `apt-get upgrade`), uninstall pip in the runtime image; scan with `--scanners vuln` |
| Deploy reads settings before Terraform wrote them | infra and deploy workflows run in parallel | rerun the deploy workflow after the infra workflow finishes |
| Lint failure blocks deploy | ruff line length, B904 (`raise … from e`) | run `ruff check` before pushing |

## 6. Checklist

1. Agree with the owner on: app2's hostname, its expected memory and disk, whether to move to 8 GB first, and
   the edge-stack cutover window.
2. In this repo: create the edge stack (§3.1), update `deploy.sh`, `compose.prod.yml` and user data, then deploy
   and check https://ipcc.clement-app.duckdns.org (health, certificate still valid, `http://` → `https://`
   redirect).
3. For app2: ECR repos, SSM parameters, instance role additions, OIDC deploy role, deploy workflow and
   `deploy.sh` (§3.2).
4. First deploy of app2. Check `https://app2.clement-app.duckdns.org/health` and that AR6 Explorer is still
   healthy. Watch `free -m` and `docker stats` under load.
5. Update `deploy/README.md` here and app2's README with the shared-host layout.
