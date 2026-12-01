"""Load output/parquet/* into Postgres + pgvector, embed chunks, resolve links across documents.

    docker compose up -d
    python pipeline/load_db.py --reset      # schema from scratch, all documents
    python pipeline/load_db.py AR6_WGI_Ch02                       # (re)load some documents only
"""
import argparse
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from ipcc_rag.db import connect, resolve_edges, vec_literal  # noqa: E402
from ipcc_rag.retrieval import DENSE_MODELS, Embedder  # noqa: E402
from ipcc_rag.text import search_text  # noqa: E402

PARQUET_DIR = ROOT / "output" / "parquet"
COLUMNS = {
    "documents": ["doc_id", "report", "kind", "title", "source_path", "page_start", "page_end", "n_pages", "raw_json", "processed_at"],
    "sections": ["section_id", "doc_id", "parent_id", "part", "kind", "number", "title", "level", "depth", "path", "page_start", "seq"],
    "elements": ["element_id", "doc_id", "section_id", "seq", "label", "text", "page_pdf", "page_printed",
                 "bbox_l", "bbox_t", "bbox_r", "bbox_b", "n_chars", "confidence_terms"],
    "figures": ["figure_id", "doc_id", "section_id", "label", "number", "caption", "pages", "page_printed", "image_paths",
                "n_pictures", "assignment", "inner_text", "figure_type", "description", "key_findings", "variables",
                "regions", "scenarios", "time_period"],
    "tables": ["table_id", "doc_id", "section_id", "seq", "kind", "label", "number", "caption", "page_pdf", "page_printed",
               "n_rows", "n_cols", "numeric_ratio", "markdown", "csv_path"],
    "table_cells": ["table_id", "row", "col", "row_span", "col_span", "text", "is_col_header", "is_row_header"],
    "edges": ["src_id", "src_type", "edge_type", "dst_type", "dst_id", "dst_report", "dst_kind", "dst_part",
              "dst_number", "dst_ref", "src_doc"],
    "chunks": ["chunk_id", "doc_id", "report", "kind", "section_id", "figure_id", "table_id", "element_ids", "seq",
               "page_start", "page_end", "page_printed", "confidence_terms", "figure_ids", "table_ids", "cross_refs",
               "context", "text", "search_text", "n_chars", "embedding"],
}
INT_COLS = {"page_start", "page_end", "n_pages", "depth", "seq", "page_pdf", "n_chars", "n_pictures", "n_rows", "n_cols",
            "row", "col", "row_span", "col_span"}


def py(v, col):
    """numpy / pandas value -> something psycopg can send."""
    if isinstance(v, np.ndarray):
        return [py(x, col) for x in v.tolist()]
    if isinstance(v, (list, tuple)):
        return [py(x, col) for x in v]
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    if isinstance(v, np.generic):
        v = v.item()
    if col in INT_COLS and isinstance(v, float):
        return int(v)
    if col == "page_printed" and v is not None:
        return str(v).split(".")[0]
    return v


def copy_rows(cur, table, df):
    cols = COLUMNS[table]
    for c in cols:
        if c not in df.columns:
            df[c] = None
    quoted = ", ".join(f'"{c}"' for c in cols)
    with cur.copy(f"COPY {table} ({quoted}) FROM STDIN") as cp:
        for row in df[cols].itertuples(index=False, name=None):
            cp.write_row([py(v, c) for v, c in zip(row, cols)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("docs", nargs="*", help="doc_ids to (re)load; default: all in output/parquet")
    ap.add_argument("--model", default="e5-large", choices=list(DENSE_MODELS))
    ap.add_argument("--reset", action="store_true", help="drop and recreate all tables")
    ap.add_argument("--threads", type=int, default=16)
    ap.add_argument("--force", action="store_true", help="reload documents already in the database")
    args = ap.parse_args()

    conn = connect()
    dim = DENSE_MODELS[args.model]["dim"]
    with conn.cursor() as cur:
        if args.reset:
            cur.execute("DROP TABLE IF EXISTS chunks, edges, table_cells, tables, figures, elements, sections, documents CASCADE")
        cur.execute((ROOT / "db" / "schema.sql").read_text().replace("{dim}", str(dim)))
        cur.execute("SELECT atttypmod FROM pg_attribute WHERE attrelid = 'chunks'::regclass AND attname = 'embedding'")
        have = cur.fetchone()["atttypmod"]
        if have != dim:
            sys.exit(f"chunks.embedding has dimension {have}, model {args.model} needs {dim}: rerun with --reset")

    doc_ids = args.docs or sorted(p.name.split("__")[0] for p in PARQUET_DIR.glob("*__documents.parquet"))
    embedder = Embedder(args.model, ROOT / "output" / "eval", threads=args.threads)
    with conn.cursor() as cur:
        cur.execute("SELECT d.doc_id, count(c.chunk_id) AS n FROM documents d LEFT JOIN chunks c USING (doc_id) GROUP BY d.doc_id")
        loaded = {r["doc_id"]: r["n"] for r in cur.fetchall()}
    t0 = time.time()
    for n, doc_id in enumerate(doc_ids, 1):
        read = lambda name: pd.read_parquet(PARQUET_DIR / f"{doc_id}__{name}.parquet")
        frames = {name: read(name) for name in COLUMNS}
        frames["edges"]["src_doc"] = doc_id
        if len(frames["figures"]):                    # file names only: the API serves them from IPCC_FIGURES_DIR / S3
            frames["figures"]["image_paths"] = frames["figures"].image_paths.map(lambda ps: [Path(p).name for p in ps])
        ch = frames["chunks"]
        if not args.force and doc_id in loaded and loaded[doc_id] == len(ch):
            print(f"[{n}/{len(doc_ids)}] {doc_id}: already loaded, skipped", flush=True)
            continue
        if len(ch):
            ch["search_text"] = ch.text.map(search_text)
            vecs = embedder.docs((ch.context + "\n" + ch.search_text).tolist())
            ch["embedding"] = [vec_literal(v) for v in vecs]
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM documents WHERE doc_id = %s", (doc_id,))     # cascades to every table
            for table in COLUMNS:
                if not len(frames[table]):
                    continue
                copy_rows(cur, table, frames[table])
        print(f"[{n}/{len(doc_ids)}] {doc_id}: {len(frames['sections'])} sections, {len(frames['elements'])} elements, "
              f"{len(ch)} chunks ({time.time() - t0:.0f}s)", flush=True)

    with conn.cursor() as cur:
        cur.execute("ANALYZE")
    for r in resolve_edges(conn):
        print(f"  {r['edge_type']:<20} {r['resolved']:>6} / {r['n']:<6} resolved")


if __name__ == "__main__":
    main()
