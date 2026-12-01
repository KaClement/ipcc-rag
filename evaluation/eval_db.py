"""Check the Postgres search against exact search: does the HNSW index return the same top 10
as an exact cosine search over all chunk embeddings? (No LLM calls, free.)

    python evaluation/eval_db.py
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from ipcc_rag import db  # noqa: E402
from ipcc_rag.retrieval import Embedder  # noqa: E402

EVAL_DIR = ROOT / "output" / "eval"


def main(model="e5-large", k=10):
    qs = pd.concat([pd.read_csv(EVAL_DIR / "questions.csv").query("keep"), pd.read_csv(EVAL_DIR / "questions_exact.csv")],
                   ignore_index=True)
    conn = db.connect()
    with conn.cursor() as cur:
        cur.execute("SELECT chunk_id, embedding::text AS e FROM chunks")
        rows = cur.fetchall()
    ids = np.array([r["chunk_id"] for r in rows])
    D = np.array([np.fromstring(r["e"].strip("[]"), sep=",") for r in rows], dtype=np.float32)
    Q = Embedder(model, EVAL_DIR).queries(qs.question.tolist())
    exact = ids[np.argsort(-(Q @ D.T), axis=1)[:, :k]]
    overlap = []
    for q, top in zip(Q, exact):
        hnsw = [r["chunk_id"] for r in db.search_dense(conn, q, k=k)]
        overlap.append(len(set(hnsw) & set(top)) / k)
    print(f"{len(qs)} questions over {len(ids)} chunks: HNSW top-{k} = exact top-{k} for "
          f"{np.mean(overlap):.1%} of results (min {min(overlap):.0%})")


if __name__ == "__main__":
    main()
