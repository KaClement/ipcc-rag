# AR6 Explorer: ask the IPCC climate report

[![deploy](https://github.com/KaClement/ipcc-rag/actions/workflows/deploy.yml/badge.svg)](https://github.com/KaClement/ipcc-rag/actions/workflows/deploy.yml)

**Live demo: [ipcc.clement-app.duckdns.org](https://ipcc.clement-app.duckdns.org)**

AR6 Explorer answers questions about the Sixth Assessment Report (AR6) of the Intergovernmental Panel on
Climate Change (IPCC), the United Nations (UN) review of climate science published in 2021–2023. It covers the
Synthesis Report (SYR) and the three Working Group reports (WGI, WGII and WGIII), 5,350 pages in all. Answers
are short, cite the page behind every claim, and show the report's own figures when they help.

> Independent project built on the published reports. Not affiliated with or endorsed by the IPCC.

![AR6 Explorer home page: question box and example questions](docs/screenshot.png)

**Example:** *"Show me the figure of temperature increase over time."* returns a short answer citing
`[WGI, SPM.1, p. 6]`, with the figure displayed under the answer. SPM stands for Summary for Policymakers.

## What it does

- **Answers from the reports only.** This is a retrieval-augmented generation (RAG) application: a Claude agent
  searches the reports with tools and writes from what it retrieved, not from its general knowledge. Every claim
  carries a `[report, p. N]` citation.
- **Checks its own citations.** Each cited page is matched against the passages the agent actually read. An
  answer with too few matches is withheld instead of shown.
- **Shows figures.** 1,377 figures were extracted and described by Claude. The agent opens the relevant ones,
  and the page displays them with a zoom view.
- **Passage search.** A second mode returns the closest passages without calling a model, filterable by report.
- **Fast on repeat questions.** Four cache layers, from identical questions down to individual model calls.

## Architecture

```mermaid
flowchart TB
    user(["User browser"])

    subgraph names ["Domain name and certificates"]
        duck["DuckDNS<br/>ipcc.clement-app.duckdns.org"]
        le["Let's Encrypt<br/>certificate authority"]
    end

    subgraph gh ["GitHub"]
        repo["Repository"]
        ci["ci.yml<br/>tests, lint, gitleaks, Trivy scan"]
        deploy["deploy.yml<br/>build, scan, push, roll out"]
        infra["infra.yml<br/>Terraform plan and apply"]
        rebuild["rebuild.yml<br/>weekly rebuild with patched bases"]
    end

    subgraph aws ["Amazon Web Services account, eu-central-1 Frankfurt"]
        oidc["IAM roles for GitHub<br/>OpenID Connect, no stored keys"]
        ecr["ECR<br/>backend and frontend images"]
        s3["S3 bucket<br/>seed dump, figures, release bundles"]
        tfstate["S3 bucket<br/>Terraform state"]
        ssm["SSM Parameter Store<br/>secrets and settings"]
        runcmd["SSM Run Command"]
        bedrock["Amazon Bedrock<br/>Claude Haiku 4.5, EU inference profile"]
        budget["AWS Budgets<br/>monthly cost alert"]
        eip["Elastic IP address"]
        ebs[("EBS data volume /data<br/>database, cache, figures, certificates")]

        subgraph asg ["Auto Scaling group: one spot instance"]
            subgraph host ["EC2 c7i-flex.large, Amazon Linux 2023, Docker Compose"]
                caddy["Caddy 2.11<br/>HTTPS, HSTS, ports 80 and 443"]
                nginx["nginx 1.31<br/>React app, rate limits, CSP"]
                api["FastAPI backend<br/>agent, guards, e5-large embeddings"]
                pg[("Postgres 16 + pgvector<br/>reports, 18,723 chunks")]
                redis[("Redis 8<br/>4 cache layers")]
            end
        end
    end

    subgraph offline ["Offline ingestion, local machine"]
        pdf["IPCC report PDFs"] --> docling["Docling conversion"]
        docling --> structure["sections, tables, cross-references,<br/>figures described by Claude, chunks + embeddings"]
        structure --> localpg[("local Postgres")]
    end

    user -->|"DNS lookup"| duck
    user -->|"HTTPS"| eip --> caddy
    caddy -->|"certificate"| le
    caddy --> nginx -->|"/api"| api
    api --> pg
    api --> redis
    api -->|"InvokeModel, instance role"| bedrock
    pg --- ebs
    redis --- ebs

    repo --> ci
    repo --> deploy
    repo --> infra
    repo --> rebuild
    deploy -->|"assume role"| oidc
    infra -->|"assume role"| oidc
    deploy -->|"push images"| ecr
    deploy -->|"release bundle"| s3
    deploy --> runcmd -->|"deploy.sh: pull, start, health check, rollback"| host
    infra --> tfstate
    host -->|"pull"| ecr
    host -->|"secrets"| ssm
    localpg -->|"seed_aws.sh: database dump + figures"| s3
    s3 -->|"restore on an empty volume"| pg
```

### What happens when you ask a question

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as nginx
    participant A as FastAPI
    participant R as Redis
    participant C as Claude on Bedrock
    participant P as Postgres

    B->>N: POST /api/ask
    N->>A: forwarded (10 questions per minute per client)
    A->>A: remove personal data
    A->>R: same or similar question already answered?
    R-->>A: cached answer, if any (returned at once)
    A->>C: on-topic check
    loop agent tool loop
        A->>C: question + tool results so far
        C-->>A: tool calls (search, get_figure, ...)
        A->>P: run the tools
        P-->>A: passages, figures, tables
    end
    C-->>A: answer with citations
    A->>A: check citations against the pages read
    A->>R: store the verified answer
    A-->>B: answer, sources, figures
```

The agent's tools: `search` (dense retrieval with e5-large embeddings), `get_section`, `get_figure`,
`get_table`, `follow_ref` (cross-references between reports) and `run_sql`, a read-only Structured Query
Language (SQL) tool for exact values in tables.

## The knowledge base

The report PDFs were converted with Docling, rebuilt into a navigable structure, and loaded into Postgres.

| Table | Rows | Content |
|---|---|---|
| documents | 73 | one per report unit: Summary for Policymakers, Technical Summary, chapters, annexes |
| sections | 8,430 | section tree rebuilt from IPCC numbering |
| figures | 1,377 | caption, image, and a Claude description (key findings, scenarios, regions) |
| tables | 1,024 | Markdown, plus individual cells in `table_cells` |
| edges | 32,363 | cross-references, resolved across reports |
| chunks | 18,723 | retrieval units with e5-large embeddings (1024 dimensions, Hierarchical Navigable Small World (HNSW) index) |

## Evaluation

Both evaluations use the Synthesis Report (SYR) and a gold dataset: questions whose answer is in a known
passage.

### Gold dataset

Claude Haiku wrote questions from 45 passages sampled across the Synthesis Report (30 text, 10 figure and 5
table passages), and each question was checked by hand. Every passage has two questions:

- **keyword:** uses the report's own wording;
- **paraphrase:** the same question in everyday words, the hard case for search.

| Type | Question | Gold passage (start) |
|---|---|---|
| keyword | What abatement options can decarbonize cement process emissions and light manufacturing according to IPCC AR6 industry mitigation? | "There are several options to reduce industrial emissions that differ by type of industry…" |
| paraphrase | How could factories that make everyday goods and the companies that make concrete cut their climate-warming pollution? | same passage |

- **Retrieval set:** 90 questions with their gold passage:
  [`evaluation/datasets/retrieval_questions.csv`](evaluation/datasets/retrieval_questions.csv).
- **Agent set:** 24 questions with a reference answer: 8 keyword, 10 paraphrase, and 6 **exact** questions
  asking for a definition, a number or an acronym:
  [`evaluation/datasets/agent_questions.csv`](evaluation/datasets/agent_questions.csv).

### Choosing the embedding model

Each method ranked all 18,723 chunks for the 90 retrieval questions
([`notebooks/retrieval_eval.ipynb`](notebooks/retrieval_eval.ipynb)). Metrics:

- **Recall@k:** is the gold passage in the top k results?
- **Mean reciprocal rank (MRR@10):** the average of 1 / rank of the gold passage, counting 0 when it is not in
  the top 10.

| Method | Recall@1 | Recall@5 | Recall@10 | MRR@10 |
|---|---|---|---|---|
| **e5-large (chosen)** | **0.489** | **0.756** | **0.833** | **0.596** |
| bge-base-en | 0.478 | 0.722 | 0.833 | 0.566 |
| Hybrid: keyword search + e5-large (reciprocal rank fusion) | 0.444 | 0.744 | 0.789 | 0.559 |
| e5-base | 0.411 | 0.689 | 0.744 | 0.524 |
| Keyword search (Best Matching 25, BM25) | 0.456 | 0.589 | 0.667 | 0.524 |

e5-large finds the gold passage in the top 10 for 83% of questions, against 67% for keyword search. Combining
the two did not help, so the app uses e5-large alone.

### Agent answers (RAGAS)

The agent answered the 24 agent questions with its tools. Claude Haiku then scored each answer with
Retrieval-Augmented Generation Assessment (RAGAS) metrics ([`evaluation/eval_agent.py`](evaluation/eval_agent.py)):

- **faithfulness:** share of the answer's claims supported by what the tools returned (no hallucination);
- **relevancy:** does the answer address the question;
- **completeness:** does it contain the key information of the reference answer.

| Question type | Faithfulness | Relevancy | Completeness |
|---|---|---|---|
| keyword (8) | 0.941 | 1.000 | 1.000 |
| paraphrase (10) | 0.989 | 1.000 | 1.000 |
| exact (6) | 0.992 | 0.958 | 0.917 |
| **All (24)** | **0.974** | **0.990** | **0.979** |

All 24 answers cited their sources. On average an answer took 3.5 tool calls and 17 s. This run used Claude
Opus 5.5 as the agent; the deployed app runs Claude Haiku 4.5 on Amazon Bedrock.

## Safety and privacy

| Risk | Mitigation |
|---|---|
| Personal data in questions | emails, phone numbers, International Bank Account Numbers (IBANs) and card numbers (Luhn-checked) are removed; such questions skip every cache |
| Prompt injection, off-topic use | on-topic check before the agent runs; the agent answers only from tool results |
| Unsupported answers | citation check; unverified answers are withheld and never cached |
| SQL tool | dedicated Postgres role: read access to 6 tables, read-only transactions, one statement, 5 s timeout |
| Abuse | 10 questions per minute per client (nginx); 16 KB request limit; cache bypass needs an admin token |
| Web | HTTPS (Hypertext Transfer Protocol Secure) with HTTP Strict Transport Security (HSTS), a strict Content Security Policy (CSP), non-root containers without Linux capabilities |

## Tech stack

| Layer | Technology |
|---|---|
| Model | Claude Haiku 4.5 on Amazon Bedrock; one setting switches to the Anthropic API |
| Backend | Python 3.14, FastAPI, Anthropic software development kit (SDK), transformers + PyTorch (e5-large embeddings on the CPU) |
| Data | Postgres 16 + pgvector, Redis 8 (vector search for the semantic cache) |
| Frontend | React 19, TypeScript, Vite, served by nginx |
| Ingestion | Docling, pandas and Parquet, Claude for figure descriptions |
| Infrastructure | Terraform; Amazon Web Services (AWS): Elastic Compute Cloud (EC2) spot instance, Elastic Container Registry (ECR), Simple Storage Service (S3), Systems Manager (SSM) Parameter Store, Identity and Access Management (IAM) with GitHub OpenID Connect (OIDC), Bedrock; Caddy with Let's Encrypt |
| Continuous integration and deployment (CI/CD) | GitHub Actions: tests, lint, gitleaks secret scan, Trivy image scan, deploy with automatic rollback |

## Run locally

Requirements: Docker, Python 3.12 or later, Node 22, and either an Anthropic API key or AWS credentials with
Bedrock access.

```bash
cp .env.example .env                  # add ANTHROPIC_API_KEY, or the Bedrock settings (see below)
python -m venv .venv && .venv/bin/pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
cd frontend && npm install && cd ..

make db                               # Postgres + pgvector on :5433, Redis on :6379
scripts/restore_db.sh output/backups/<file>.dump    # or `make pipeline` to build it (hours on a CPU)
make api                              # API on http://localhost:8000/docs
make web                              # web app on http://localhost:5173
```

Or everything in containers: `make stack`, then open http://localhost:8080. Tests: `make test`.

### Configuration

| Variable | Default | |
|---|---|---|
| `IPCC_LLM_PROVIDER` | `anthropic` | `anthropic` (uses `ANTHROPIC_API_KEY`) or `bedrock` (uses AWS credentials and `AWS_REGION`) |
| `IPCC_AGENT_MODEL` | `claude-haiku-5-5` | on Bedrock, an inference profile ID such as `eu.anthropic.claude-haiku-4-5-20251001-v1:0` |
| `IPCC_AGENT_EFFORT` | `medium` | reasoning effort, for models that support it |
| `IPCC_TOPIC_CHECK` | `1` | screen off-topic questions before the agent runs |
| `IPCC_DATABASE_URL` | local Postgres | main database |
| `IPCC_AGENT_DATABASE_URL` | local Postgres | read-only role for the SQL tool (created at startup) |
| `IPCC_REDIS_URL` | local Redis | empty disables caching |
| `IPCC_CACHE_TTL_DAYS` | `7` | how long cached entries live |
| `IPCC_ADMIN_TOKEN` | empty | allows `no_cache` on `/api/ask` |

## Deployment

A merge to `main` runs the tests and scans, builds both images, pushes them to ECR, and deploys them over SSM
to a single EC2 spot instance running Docker Compose. The deploy script checks health over HTTPS and rolls back
to the previous release if the new one is unhealthy. The stack costs about $40 a month, plus model usage.
Runbook, costs and first setup: [deploy/README.md](deploy/README.md).

## API

| Method | Path | |
|---|---|---|
| GET | `/health` | database check |
| POST | `/api/ask` | agent answer with sources, figures and checks (`{"question"}`) |
| POST | `/api/search` | passage search, no model call (`{"query", "reports", "kind", "k"}`) |
| GET | `/api/figures/{id}` | figure metadata and description |
| GET | `/api/figures/{id}/image/{i}` | figure image |
| GET | `/api/sections/{id}` | section text |

Interactive documentation at `/docs` when running locally.

## Caching

| Layer | Key | Skips |
|---|---|---|
| 1. Exact | normalised question + model | the whole agent run |
| 2. Semantic | question embedding with cosine similarity ≥ 0.96 **and** the same key terms (numbers, years, °C, scenario codes, report names) | the whole agent run |
| 3. Retrieval | search query + filters + number of results + embedding model | embedding and vector search |
| 4. Model call | the full Claude request | one Claude call |

Every key includes a hash of the loaded corpus, so reloading the reports invalidates the cache. If Redis is
down, the API keeps working uncached. The 0.96 threshold and the key-term rule were calibrated with
`evaluation/semantic_threshold.py`: by similarity alone, "sea level rise by 2100 under SSP1-2.6" and
"…under SSP5-8.5" score 0.968, although these two Shared Socioeconomic Pathways (SSP) scenarios give very
different answers.

## Repository layout

```
backend/        FastAPI app (app/) and runtime library (ipcc_rag/: agent, guards, cache, db, retrieval), tests
frontend/       React + TypeScript web app, nginx configuration
pipeline/       ingestion: PDF -> Docling JSON -> structure, figures, chunks -> Postgres (run_all.sh, resumable)
evaluation/     retrieval and agent evaluation, cache threshold study
db/schema.sql   Postgres schema
infra/          Terraform for AWS
deploy/         production compose file, Caddyfile, deploy script, runbook
scripts/        database backup and restore, upload of the seed data to S3
notebooks/      exploration: preprocessing, retrieval model comparison
docs/           screenshot
```

## Data and credits

The reports are © IPCC and are used here for question answering with citations back to the original pages:
[ipcc.ch/assessment-report/ar6](https://www.ipcc.ch/assessment-report/ar6/). The PDFs and generated artefacts
are not stored in this repository.

## License

The code is released under the [MIT License](LICENSE). The IPCC reports and figures are not covered by it and
remain © IPCC.
