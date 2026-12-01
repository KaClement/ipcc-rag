#!/bin/bash
# Roll out one release on the EC2 host: secrets from SSM, images from ECR, then docker compose.
#   sudo bash /opt/ipcc/deploy.sh <image-tag>
# Run by the deploy workflow (SSM Run Command) and by user data when a new instance boots.
# On an empty data volume it first loads the corpus seed from S3. If the new release does not become
# healthy, it switches back to the previous one and exits non-zero.
set -euo pipefail
TAG=${1:?usage: deploy.sh <image-tag>}
cd /opt/ipcc
# shellcheck source=/dev/null
. ./instance.env                       # REGION, BUCKET, REGISTRY, PARAM_PREFIX (written at first boot)
export AWS_DEFAULT_REGION=$REGION

# Secrets -> .env, readable by root only. /ipcc-rag/redis_password -> REDIS_PASSWORD=...
umask 077
{
  aws ssm get-parameters-by-path --path "$PARAM_PREFIX" --with-decryption \
      --query 'Parameters[].[Name,Value]' --output text |
    while IFS=$'\t' read -r name value; do
      printf '%s=%s\n' "$(basename "$name" | tr '[:lower:]' '[:upper:]')" "$value"
    done
  printf 'REGISTRY=%s\nIMAGE_TAG=%s\nAWS_REGION=%s\n' "$REGISTRY" "$TAG" "$REGION"
} > .env.new
mv .env.new .env
if grep -q '^LLM_PROVIDER=anthropic$' .env && grep -q '^ANTHROPIC_API_KEY=set-me$' .env; then
  echo "WARNING: the Anthropic API key is not set ($PARAM_PREFIX/anthropic_api_key); /api/ask will fail" >&2
fi

compose() { docker compose -f compose.prod.yml --env-file .env "$@"; }

aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY"
compose pull --quiet
compose up -d --wait ipcc-pg ipcc-redis

# Empty data volume: load the corpus and the figure images from the seed (scripts/seed_aws.sh)
if ! compose exec -T ipcc-pg psql -U ipcc -d ipcc -tAc "SELECT to_regclass('public.chunks')" | grep -q chunks; then
  echo "empty database: restoring s3://$BUCKET/seed/ipcc.dump"
  aws s3 cp --only-show-errors "s3://$BUCKET/seed/ipcc.dump" /tmp/ipcc.dump
  # --no-privileges: the API creates the ipcc_agent role and its grants at startup
  compose exec -T ipcc-pg pg_restore -U ipcc -d ipcc --no-owner --no-privileges < /tmp/ipcc.dump ||
    echo "pg_restore reported errors (checked below)" >&2
  rm -f /tmp/ipcc.dump
  n=$(compose exec -T ipcc-pg psql -U ipcc -d ipcc -tAc "SELECT count(*) FROM chunks")
  [ "$n" -gt 0 ] || { echo "restore failed: no chunks" >&2; exit 1; }
fi
aws s3 sync --only-show-errors "s3://$BUCKET/seed/figures/" /data/figures/
chmod -R a+rX /data/figures            # the umask above makes them root-only; the API runs as a non-root user

# Shared entry point (deploy/edge): this app installs it; other apps on the host only add a site file.
mkdir -p /data/caddy /opt/edge/sites
chmod 755 /opt/edge /opt/edge/sites
docker network create edge >/dev/null 2>&1 || true
install -m 644 edge/compose.yml edge/Caddyfile /opt/edge/
SITE=$(sed -n 's/^SITE_ADDRESS=//p' .env)
sed "s|__SITE_ADDRESS__|${SITE:-:80}|" ipcc.caddy > /opt/edge/sites/ipcc.caddy
chmod 644 /opt/edge/sites/ipcc.caddy
edge() { docker compose -p edge -f /opt/edge/compose.yml "$@"; }
# Start Caddy, or reload it so it reads the site files again (a reload keeps the old config if the new one fails)
edge_up() {
  edge up -d --remove-orphans || return 1
  for _ in $(seq 1 15); do    # a just-started Caddy needs a moment before its admin endpoint answers
    edge exec -T caddy caddy reload --config /etc/caddy/Caddyfile 2>/dev/null && return 0
    sleep 2
  done
  echo "Caddy did not accept the site files" >&2
  return 1
}

# End-to-end check through Caddy: plain HTTP on the IP, or HTTPS (certificate included) with a domain
health() {
  case "${SITE:-:80}" in
    :*) curl -fsS --retry 10 --retry-delay 3 --retry-all-errors http://localhost/health >/dev/null ;;
    *)  curl -fsS --retry 20 --retry-delay 3 --retry-all-errors --resolve "$SITE:443:127.0.0.1" "https://$SITE/health" >/dev/null ;;
  esac
}

PREVIOUS=$(cat .current_tag 2>/dev/null || true)
# The backend image has a healthcheck; loading the embedding model takes about a minute.
# --remove-orphans: removes the Caddy container of the releases from before the edge stack (cutover: AR6
# Explorer is unreachable for a few seconds, between that removal and the edge Caddy taking over the ports)
if ! compose up -d --wait --wait-timeout 300 --remove-orphans backend frontend || ! edge_up || ! health; then
  echo "release $TAG is not healthy" >&2
  compose logs --tail 50 backend >&2 || true
  if [ -n "$PREVIOUS" ] && [ "$PREVIOUS" != "$TAG" ]; then
    sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=$PREVIOUS/" .env
    compose up -d --wait --wait-timeout 300 backend frontend || true
    echo "rolled back to $PREVIOUS" >&2
  fi
  exit 1
fi

echo "$TAG" > .current_tag
docker image prune -af >/dev/null      # keep the disk for the images in use
echo "deployed $TAG"
