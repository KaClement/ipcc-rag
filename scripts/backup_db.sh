#!/usr/bin/env bash
# Dump the local database (custom format, compressed) to output/backups/ipcc_YYYYMMDD.dump
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p output/backups
out="output/backups/ipcc_$(date +%Y%m%d).dump"
docker exec ipcc-pg pg_dump -U ipcc -d ipcc -Fc -Z 6 > "$out"
echo "$out ($(du -h "$out" | cut -f1))"
