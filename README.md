# IPCC AR6 RAG

Agentic, multimodal retrieval over the IPCC Sixth Assessment Report: the Synthesis Report (SYR) and the three
Working Group reports (WGI, WGII, WGIII), 5,350 pages. Claude answers questions with tools over a Postgres
knowledge base and cites every finding as `[report, location, p. N]`.

## Layout

```
backend/            FastAPI API + the runtime library, Dockerfile, tests
  app/              HTTP layer: routes, settings, request/response models
  ipcc_rag/         db (pgvector search, navigation), retrieval (e5-large), agent (Claude + tools), text
  tests/
frontend/           React + TypeScript (Vite) web app, served by nginx in production
pipeline/           offline ingestion: PDF -> Docling JSON -> Parquet -> Postgres
  ipcc_pipeline/    units (report splitting), structure (sections/figures/tables/links/chunks), annotate (figures, Claude)
evaluation/         retrieval and agent evaluation (RAGAS metrics with Claude Haiku as judge)
scripts/            database backup/restore, S3 upload
db/schema.sql       Postgres schema (8 tables, HNSW index)
infra/              Terraform: ECR, spot EC2 host, S3, secrets, GitHub OIDC roles (see deploy/README.md)
deploy/             production compose file + deploy script run on the host
notebooks/          exploration: preprocessing, retrieval model comparison
.github/workflows/  ci, deploy, infra, rebuild
data/, output/      PDFs and generated artefacts (not in git)
```

## Data model

| table | rows | content |
|---|---|---|
| documents | 73 | one per report unit (SPM, TS, chapter, annex) |
| sections | 8,430 | section tree rebuilt from IPCC numbering |
| figures | 1,377 | caption + Claude Haiku annotation; images in `output/figures` |
| tables | 1,024 | Markdown + `table_cells` |
| edges | 32,363 | cross-references, resolved across reports |
| chunks | 18,723 | retrieval units with e5-large embeddings (1024-d, HNSW) |

## Run locally

```bash
cp .env.example .env                          # add ANTHROPIC_API_KEY
python -m venv .venv && .venv/bin/pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
cd frontend && npm install && cd ..

make db                                       # Postgres + pgvector on :5433, Redis on :6379
scripts/restore_db.sh output/backups/<file>.dump   # or run the pipeline (hours on CPU)
make api                                      # http://localhost:8000/docs
make web                                      # http://localhost:5173
```

Or everything in containers: `make stack`, then http://localhost:8080.

## API

| method | path | |
|---|---|---|
| GET | `/health` | database check |
| POST | `/api/search` | dense search, no LLM (`{"query", "reports", "kind", "k"}`) |
| POST | `/api/ask` | agent answer + sources (`{"question"}`) |
| GET | `/api/figures/{id}` | figure metadata and annotation |
| GET | `/api/figures/{id}/image/{i}` | figure image |
| GET | `/api/sections/{id}` | section text |
| GET | `/api/cache/stats` | hit/miss counters per cache layer |

## Caching (Redis 8)

| layer | key | skips |
|---|---|---|
| L1 exact | normalised question + agent model | the whole agent run |
| L2 semantic | question embedding, cosine ≥ 0.96 **and** same key terms (numbers, years, °C, SSP codes, report names) | the whole agent run |
| L3 retrieval | search query + filters + k + embedding model | query embedding + pgvector search |
| L4 LLM | full Claude request (model, prompt, tools, messages so far) | one Claude call |

Every key includes the corpus version (hash of the loaded documents), so reloading the reports invalidates
everything; entries expire after 30 days. Redis down → the API runs uncached. `{"no_cache": true}` on
`/api/ask` bypasses all layers. The 0.96 threshold and the key-term guard come from
`evaluation/semantic_threshold.py`: with similarity alone, "sea level rise by 2100 under SSP1-2.6" and
"…under SSP5-8.5" score 0.968.

## Pipeline

```bash
pipeline/run_all.sh                           # convert -> structure -> annotate -> chunks -> load; resumable
python pipeline/load_db.py AR6_WGI_Ch02       # reload one unit
```

## Evaluation (SYR)

| | |
|---|---|
| retrieval, e5-large | MRR@10 0.596, R@10 0.833 (BM25 0.524) |
| agent, 24 questions | faithfulness 0.974, relevancy 0.990, completeness 0.979, cited 100% |
| cost | about $0.09 and 17 s per question (Claude Opus 5.5) |
