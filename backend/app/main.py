"""HTTP API over the IPCC AR6 knowledge base.

    uvicorn app.main:app --reload --port 8000        (from backend/)

GET  /health                          liveness + database check
POST /api/search                      dense search (no LLM, free)
POST /api/ask                         agent answer with citations (Claude + tools)
GET  /api/figures/{figure_id}         figure metadata and annotation
GET  /api/figures/{figure_id}/image/{i}   figure image (local files now, S3 later)
GET  /api/sections/{section_id}       section text and sub-sections
"""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from ipcc_rag import db
from ipcc_rag.agent import IPCCAgent
from ipcc_rag.retrieval import Embedder

from .config import settings
from .schemas import AskRequest, AskResponse, Figure, Passage, SearchRequest, SearchResponse

state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.load_models:
        embedder = Embedder(settings.embed_model, threads=settings.threads)
        state["embedder"] = embedder
        state["agent"] = IPCCAgent(model=settings.agent_model, effort=settings.agent_effort, embedder=embedder)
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


def _passage(row, score=None) -> Passage:
    return Passage(**{k: row.get(k) for k in Passage.model_fields if k != "score"}, score=score)


# --- routes -----------------------------------------------------------------------------------------------
@app.get("/health")
def health(conn=Depends(get_conn)):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM chunks")
        n = cur.fetchone()["n"]
    return {"status": "ok", "chunks": n, "models_loaded": "embedder" in state}


@app.post("/api/search", response_model=SearchResponse)
def search(req: SearchRequest, conn=Depends(get_conn), embedder: Embedder = Depends(get_embedder)):
    qvec = embedder.queries([req.query])[0]
    hits = db.search_dense(conn, qvec, k=req.k, reports=req.reports, kinds=[req.kind] if req.kind else None)
    scores = {h["chunk_id"]: float(h["score"]) for h in hits}
    rows = db.fetch_chunks(conn, list(scores))
    return SearchResponse(passages=[_passage(r, scores[r["chunk_id"]]) for r in rows])


@app.post("/api/ask", response_model=AskResponse)
def ask(req: AskRequest, conn=Depends(get_conn), agent: IPCCAgent = Depends(get_agent)):
    res = agent.ask(req.question, conn=conn)
    seen = list(dict.fromkeys(res.chunk_ids))                    # unique, in retrieval order
    sources = [_passage(r) for r in db.fetch_chunks(conn, seen)]
    return AskResponse(answer=res.answer, sources=sources, tool_calls=res.tool_calls, usage=res.usage)


@app.get("/api/figures/{figure_id}", response_model=Figure)
def figure(figure_id: str, conn=Depends(get_conn)):
    f = db.get_figure(conn, figure_id)
    if not f:
        raise HTTPException(404, "figure not found")
    images = [f"/api/figures/{figure_id}/image/{i}" for i in range(len(f.get("image_paths") or []))]
    return Figure(**{k: f.get(k) for k in Figure.model_fields if k != "images"}, images=images)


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
