"""HTTP API over the IPCC AR6 knowledge base.

    uvicorn app.main:app --reload --port 8000        (from backend/)

GET  /health                          liveness + database check
POST /api/search                      dense search (no LLM, free)
POST /api/ask                         agent answer with citations (Claude + tools)
GET  /api/figures/{figure_id}         figure metadata and annotation
GET  /api/figures/{figure_id}/image/{i}   figure image (local files now, S3 later)
GET  /api/sections/{section_id}       section text and sub-sections
GET  /api/cache/stats                 hit/miss counters of the four cache layers
"""
import hmac
from contextlib import asynccontextmanager

import anthropic
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from ipcc_rag import db, guard
from ipcc_rag.agent import IPCCAgent, search_chunks
from ipcc_rag.cache import Cache
from ipcc_rag.retrieval import DENSE_MODELS, Embedder

from .config import settings
from .schemas import AskRequest, AskResponse, Figure, Passage, SearchRequest, SearchResponse

state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.load_models:
        with db.connect(settings.database_url) as conn:
            version = db.corpus_version(conn)
            db.ensure_agent_role(conn, settings.agent_database_url)
        embedder = Embedder(settings.embed_model, threads=settings.threads)
        cache = Cache.from_url(settings.redis_url, version, ttl_days=settings.cache_ttl_days,
                               semantic_threshold=settings.semantic_threshold, dim=DENSE_MODELS[settings.embed_model]["dim"])
        state.update(embedder=embedder, cache=cache)
        state["agent"] = IPCCAgent(model=settings.agent_model, effort=settings.agent_effort, embedder=embedder, cache=cache,
                                   agent_db_url=settings.agent_database_url, topic_check=settings.topic_check,
                                   provider=settings.llm_provider)
    yield
    state.clear()


app = FastAPI(title="IPCC AR6 RAG", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST"], allow_headers=["*"])


# --- dependencies (overridden in tests) ----------------------------------------------------------------
def get_conn():
    conn = db.connect(settings.database_url)
    try:
        yield conn
    finally:
        conn.close()


def get_embedder() -> Embedder:
    if "embedder" not in state:
        raise HTTPException(503, "embedding model not loaded")
    return state["embedder"]


def get_agent() -> IPCCAgent:
    if "agent" not in state:
        raise HTTPException(503, "agent not loaded")
    return state["agent"]


def get_cache() -> Cache | None:
    return state.get("cache")


def _passage(row, score=None) -> Passage:
    return Passage(**{k: row.get(k) for k in Passage.model_fields if k != "score"}, score=score)


def _figure(conn, figure_id) -> Figure | None:
    f = db.get_figure(conn, figure_id)
    if not f:
        return None
    images = [f"/api/figures/{f['figure_id']}/image/{i}" for i in range(len(f.get("image_paths") or []))]
    return Figure(**{k: f.get(k) for k in Figure.model_fields if k != "images"}, images=images)


# --- routes -----------------------------------------------------------------------------------------------
@app.get("/health")
def health(conn=Depends(get_conn)):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM chunks")
        n = cur.fetchone()["n"]
    return {"status": "ok", "chunks": n, "models_loaded": "embedder" in state, "cache": state.get("cache") is not None}


@app.post("/api/search", response_model=SearchResponse)
def search(req: SearchRequest, conn=Depends(get_conn), embedder: Embedder = Depends(get_embedder),
           cache: Cache | None = Depends(get_cache)):
    query, pii = guard.scrub_pii(req.query)
    if pii:                                                       # nothing about this query is cached
        cache = None
    hits = search_chunks(conn, embedder, query, req.reports, [req.kind] if req.kind else None, req.k, cache)
    scores = {h["chunk_id"]: h["score"] for h in hits}
    rows = db.fetch_chunks(conn, list(scores))
    return SearchResponse(passages=[_passage(r, scores[r["chunk_id"]]) for r in rows])


@app.post("/api/ask", response_model=AskResponse)
def ask(req: AskRequest, conn=Depends(get_conn), agent: IPCCAgent = Depends(get_agent),
        x_admin_token: str | None = Header(default=None)):
    if req.no_cache and not (settings.admin_token and x_admin_token
                             and hmac.compare_digest(x_admin_token.encode(), settings.admin_token.encode())):
        raise HTTPException(403, "no_cache requires the admin token")
    try:
        res = agent.ask(req.question, conn=conn, use_cache=not req.no_cache)
    except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError) as e:
        # still failing after the client's retries: the model service is busy, not a bug
        raise HTTPException(503, "The model service is busy. Please try again in a minute.",
                            headers={"Retry-After": "60"}) from e
    seen = list(dict.fromkeys(res.chunk_ids))                    # unique, in retrieval order
    sources = [_passage(r) for r in db.fetch_chunks(conn, seen)]
    figures = [fig for fid in res.figure_ids[:3] if (fig := _figure(conn, fid))]
    return AskResponse(answer=res.answer, sources=sources, figures=figures, tool_calls=res.tool_calls, usage=res.usage,
                       verified=res.verified, checks=res.checks, notices=res.notices, blocked=res.blocked,
                       cache=res.cache, similarity=res.similarity)


@app.get("/api/cache/stats")
def cache_stats(cache: Cache | None = Depends(get_cache)):
    return cache.stats() if cache else {"enabled": False}


@app.get("/api/figures/{figure_id}", response_model=Figure)
def figure(figure_id: str, conn=Depends(get_conn)):
    if not (f := _figure(conn, figure_id)):
        raise HTTPException(404, "figure not found")
    return f


@app.get("/api/figures/{figure_id}/image/{i}")
def figure_image(figure_id: str, i: int, conn=Depends(get_conn)):
    f = db.get_figure(conn, figure_id)
    paths = (f or {}).get("image_paths") or []
    if not 0 <= i < len(paths):
        raise HTTPException(404, "image not found")
    path = settings.figures_dir / paths[i].rsplit("/", 1)[-1]          # file name only: never a client path
    if not path.is_file():
        raise HTTPException(404, "image file missing")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/sections/{section_id}")
def section(section_id: str, conn=Depends(get_conn)):
    s = db.get_section(conn, section_id)
    if not s:
        raise HTTPException(404, "section not found")
    return s
