#!/usr/bin/env bash
# Full local run, resumable: every step skips what is already done.
#   systemd-run --user --unit=ipcc-run-all -p CPUQuota=1000% bash pipeline/run_all.sh
# CPU: capped by systemd (CPUQuota) and by thread counts (IPCC_THREADS).
set -uo pipefail
cd "$(dirname "$0")/.."
export IPCC_THREADS="${IPCC_THREADS:-10}" OMP_NUM_THREADS="${IPCC_THREADS:-10}" MKL_NUM_THREADS="${IPCC_THREADS:-10}"
export HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1
# psycopg: use the venv's if installed, else the link folder output/.pyshim
.venv/bin/python -c "import psycopg" 2>/dev/null || export PYTHONPATH="$PWD/output/.pyshim"
PY=.venv/bin/python
step() { echo "=== $(date '+%F %T') $*"; }

step "postgres";  docker compose up -d ipcc-pg && sleep 5
step "convert";   $PY pipeline/convert.py                                  || echo "convert exited $?"
step "structure"; $PY pipeline/run_pipeline.py structure ${STRUCTURE_FLAGS:-}|| echo "structure exited $?"
step "annotate";  $PY pipeline/run_pipeline.py annotate                    || echo "annotate exited $?"
step "chunks";    $PY pipeline/run_pipeline.py chunks                      || echo "chunks exited $?"
step "load";      $PY pipeline/load_db.py --threads "$IPCC_THREADS"        || echo "load exited $?"
step "done"
