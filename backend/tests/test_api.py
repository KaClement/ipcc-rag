"""API tests without Postgres or models: dependencies are replaced by fakes."""
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import main
from ipcc_rag.agent import Result

ROW = {"chunk_id": "c1", "report": "WGI", "kind": "text", "context": "WGI > SPM > A.1", "page_printed": "4",
       "text": "Global surface temperature was 1.1°C higher in 2011-2020 than 1850-1900.",
       "section_id": "s1", "figure_id": None, "table_id": None}


class FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a, **kw):
        pass

    def fetchone(self):
        return {"n": 1}


class FakeConn:
    def cursor(self):
        return FakeCursor()


class FakeEmbedder:
    def queries(self, texts):
        return np.zeros((len(texts), 4), dtype=np.float32)


class FakeAgent:
    def ask(self, question, conn=None, use_cache=True):
        return Result(answer="About 1.1°C [WGI, SPM A.1, p. 4].", chunk_ids=["c1", "c1"],
                      tool_calls=[{"tool": "search", "args": {"query": question}}], usage={"turns": 2})


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main.db, "search_dense", lambda conn, q, k, **f: [{"chunk_id": "c1", "score": 0.9}])
    monkeypatch.setattr(main.db, "fetch_chunks", lambda conn, ids: [ROW for i in ids if i == "c1"])
    main.app.dependency_overrides = {main.get_conn: lambda: FakeConn(), main.get_embedder: lambda: FakeEmbedder(),
                                     main.get_agent: lambda: FakeAgent()}
    yield TestClient(main.app)
    main.app.dependency_overrides = {}


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_search(client):
    r = client.post("/api/search", json={"query": "how much warming", "reports": ["WGI"], "k": 5})
    assert r.status_code == 200
    p = r.json()["passages"][0]
    assert p["chunk_id"] == "c1" and p["score"] == pytest.approx(0.9)


def test_search_validates_report(client):
    assert client.post("/api/search", json={"query": "warming", "reports": ["AR5"]}).status_code == 422


def test_ask_dedupes_sources(client):
    r = client.post("/api/ask", json={"question": "How much has the world warmed?"})
    assert r.status_code == 200
    body = r.json()
    assert "1.1°C" in body["answer"]
    assert [s["chunk_id"] for s in body["sources"]] == ["c1"]


def test_models_not_loaded_returns_503():
    main.app.dependency_overrides = {main.get_conn: lambda: FakeConn()}
    try:
        r = TestClient(main.app).post("/api/search", json={"query": "warming"})
        assert r.status_code == 503
    finally:
        main.app.dependency_overrides = {}


def test_no_cache_needs_admin_token(client, monkeypatch):
    q = {"question": "How much has the world warmed?", "no_cache": True}
    assert client.post("/api/ask", json=q).status_code == 403
    monkeypatch.setattr(main, "settings", main.settings.__class__(admin_token="s3cret"))
    assert client.post("/api/ask", json=q, headers={"X-Admin-Token": "wrong"}).status_code == 403
    assert client.post("/api/ask", json=q, headers={"X-Admin-Token": "s3cret"}).status_code == 200
