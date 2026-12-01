#!/usr/bin/env bash
# One-off (and after reloading the corpus): copy the local database and figure images to the S3 seed
# that deploy.sh restores on an empty data volume.
#   BUCKET=$(terraform -chdir=infra output -raw bucket) scripts/seed_aws.sh
# Needs the local stack (docker compose up -d ipcc-pg) and AWS credentials allowed to write the bucket.
set -euo pipefail
: "${BUCKET:?set BUCKET, e.g. BUCKET=\$(terraform -chdir=infra output -raw bucket)}"
cd "$(dirname "$0")/.."

dump=$(mktemp)
trap 'rm -f "$dump"' EXIT
docker exec ipcc-pg pg_dump -U ipcc -d ipcc -Fc > "$dump"
echo "database dump: $(du -h "$dump" | cut -f1)"
aws s3 cp --only-show-errors "$dump" "s3://$BUCKET/seed/ipcc.dump"
aws s3 sync --only-show-errors --delete output/figures/ "s3://$BUCKET/seed/figures/"
echo "seed uploaded to s3://$BUCKET/seed/"
