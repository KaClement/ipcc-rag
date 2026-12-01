"""Preprocessing pipeline for every converted unit: structure -> annotate figures -> chunks -> Parquet.

    python pipeline/run_pipeline.py structure            # raw JSON -> sections/elements/figures/tables/edges
    python pipeline/run_pipeline.py annotate             # all figures, Claude Haiku via the Batches API
    python pipeline/run_pipeline.py chunks
    python pipeline/run_pipeline.py all

Stages are resumable: structure skips units already in output/parquet (use --force),
annotate only sends figures missing from the cache, chunks are always rebuilt (cheap).
"""
import argparse
import sys
import time
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
load_dotenv(ROOT / ".env")
from ipcc_pipeline import annotate as ann  # noqa: E402
from ipcc_pipeline.structure import build_chunks, load_parquet, structure, write_parquet  # noqa: E402

OUT = ROOT / "output"
RAW_DIR, PARQUET_DIR = OUT / "raw", OUT / "parquet"
FIGURES_DIR, TABLES_DIR, ANNOT_DIR = OUT / "figures", OUT / "tables", OUT / "annotations"


def units(only):
    u = pd.read_csv(OUT / "units.csv")
    u = u[u.doc_id.map(lambda d: (RAW_DIR / f"{d}.json").exists())]
    return [r for r in u.to_dict("records") if not only or r["doc_id"] in only]


def stage_structure(only, force):
    for d in (PARQUET_DIR, FIGURES_DIR, TABLES_DIR):
        d.mkdir(parents=True, exist_ok=True)
    for u in units(only):
        if not force and (PARQUET_DIR / f"{u['doc_id']}__sections.parquet").exists():
            continue
        t0 = time.time()
        try:
            out = structure(u, RAW_DIR / f"{u['doc_id']}.json", FIGURES_DIR, TABLES_DIR, verbose=True)
            out["chunks"] = pd.DataFrame()                      # built in the chunks stage
            write_parquet(out, PARQUET_DIR)
            print(f"   ({time.time() - t0:.0f}s)", flush=True)
        except Exception as e:
            print(f"FAIL {u['doc_id']}: {type(e).__name__}: {e}", flush=True)


def stage_annotate(only, limit):
    cache = ann.Cache(ANNOT_DIR)
    jobs, docs = [], {}
    for u in units(only):
        if not (PARQUET_DIR / f"{u['doc_id']}__documents.parquet").exists():
            continue                                          # converted but not structured yet
        out = load_parquet(u["doc_id"], PARQUET_DIR)
        docs[u["doc_id"]] = out
        path = out["sections"].set_index("section_id").path
        el = out["elements"].set_index("element_id").text if len(out["elements"]) else {}
        e = out["edges"]
        for f in out["figure_rows"]:
            cites = e.loc[(e.dst_id == f["figure_id"]) & (e.src_type == "element"), "src_id"][:3] if len(e) else []
            citing = [el[s][:600] for s in cites]
            ctx = ann.figure_context(out["report"], path.get(f.get("section_id")), f, citing)
            jobs.append((u["doc_id"], ann.cache_key(f), (f, ctx)))
    if limit:
        jobs = jobs[:limit]
    todo = [(d, k, ann.request_params(f, ctx)) for d, k, (f, ctx) in jobs if ann.Cache.get(cache, d, k) is None]
    if todo:
        ann.annotate_batch(todo, cache)
    # write annotations back into the figures tables
    for doc_id, out in docs.items():
        figs = pd.DataFrame(out["figure_rows"])
        if not len(figs):
            continue
        for i, f in figs.iterrows():
            res = cache.get(doc_id, ann.cache_key(f))
            for k in ann.FIELDS:
                figs.at[i, k] = res.get(k) if res else None
        figs.to_parquet(PARQUET_DIR / f"{doc_id}__figures.parquet", index=False)
    n = sum(cache.get(d, k) is not None for d, k, _ in jobs)
    print(f"annotated: {n}/{len(jobs)} figures")


def stage_chunks(only, max_chars):
    total = {}
    for u in units(only):
        if not (PARQUET_DIR / f"{u['doc_id']}__documents.parquet").exists():
            continue
        out = load_parquet(u["doc_id"], PARQUET_DIR)
        ch = build_chunks(out, max_chars)
        ch.to_parquet(PARQUET_DIR / f"{u['doc_id']}__chunks.parquet", index=False)
        if not len(ch):
            print(f"  {u['doc_id']}: 0 chunks")
            continue
        for k, v in ch.kind.value_counts().items():
            total[k] = total.get(k, 0) + v
    print("chunks:", total)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["structure", "annotate", "chunks", "all"])
    ap.add_argument("docs", nargs="*")
    ap.add_argument("--max-chars", type=int, default=2000)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--limit", type=int, default=None, help="annotate at most N figures (testing)")
    args = ap.parse_args()
    only = set(args.docs)
    if args.stage in ("structure", "all"):
        stage_structure(only, args.force)
    if args.stage in ("annotate", "all"):
        stage_annotate(only, args.limit)
    if args.stage in ("chunks", "all"):
        stage_chunks(only, args.max_chars)


if __name__ == "__main__":
    main()
