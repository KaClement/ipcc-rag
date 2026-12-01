# Common tasks. Run from the repository root.
PY ?= .venv/bin/python

.PHONY: db api web test lint stack backup pipeline

db:          ## start Postgres + pgvector (port 5433)
	docker compose up -d --wait ipcc-pg ipcc-redis

api: db      ## API with auto-reload on :8000
	cd backend && ../$(PY) -m uvicorn app.main:app --reload --port 8000

web:         ## web app with hot reload on :5173 (proxies /api to :8000)
	cd frontend && npm run dev

test:        ## backend tests
	cd backend && ../$(PY) -m pytest -q

lint:
	cd backend && ../$(PY) -m ruff check .
	cd frontend && npm run typecheck

stack:       ## everything in containers: web on :8080, API on :8000
	docker compose --profile app up -d --build

backup:      ## dump the database to output/backups/
	scripts/backup_db.sh

pipeline:    ## full ingestion, resumable (hours on CPU)
	pipeline/run_all.sh
