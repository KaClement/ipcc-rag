#!/usr/bin/env bash
# Restore a dump into the local database (replaces existing tables):  scripts/restore_db.sh output/backups/ipcc_YYYYMMDD.dump
set -euo pipefail
cd "$(dirname "$0")/.."
dump="${1:?usage: scripts/restore_db.sh <file.dump>}"
docker compose up -d --wait ipcc-pg
docker exec -i ipcc-pg pg_restore -U ipcc -d ipcc --clean --if-exists --no-owner < "$dump"
docker exec ipcc-pg psql -U ipcc -d ipcc -tAc "SELECT count(*) || ' chunks' FROM chunks"
