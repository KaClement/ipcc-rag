"""End-to-end agent evaluation (RAGAS-style metrics, Claude Haiku as judge).

    python evaluation/eval_agent.py                       # output/eval/questions_agent.csv
    python evaluation/eval_agent.py --questions output/eval/questions_agent_all.csv --tag all

Per question: the agent answers with its tools; the judge scores
- faithfulness: share of the answer's claims supported by what the tools returned (hallucination check),
- relevancy: does the answer address the question (0-1),
- completeness: does the answer contain the key information of the reference passage (0 / 0.5 / 1),
- cited: the answer cites at least one [report, location, p. N].
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

import anthropic
import pandas as pd
from dotenv import load_dotenv
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
load_dotenv(ROOT / ".env")
from ipcc_rag.agent import IPCCAgent  # noqa: E402

EVAL_DIR = ROOT / "output" / "eval"
JUDGE = "claude-haiku-5-5"
PRICES = {"claude-opus-5-5": (4, 20), "claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.10, 0.50)}


class Claim(BaseModel):
    claim: str
    supported: bool


class Faithfulness(BaseModel):
    claims: list[Claim]


class Scores(BaseModel):
    relevancy: Literal[0, 1, 2, 3, 4]
    completeness: Literal[0, 1, 2]


def judge_faithfulness(client, answer, contexts):
    ctx = "\n\n---\n\n".join(contexts)[:150_000]
    r = client.messages.parse(
        model=JUDGE, max_tokens=8000, output_format=Faithfulness, output_config={"effort": "low"},
        system="List the factual claims made in the ANSWER (skip citations and hedging phrases). For each claim, "
               "say whether it is supported by the CONTEXT (tool outputs the answer was written from). "
               "Supported means the context states it or it follows directly; numbers must match.",
        messages=[{"role": "user", "content": f"CONTEXT:\n{ctx}\n\nANSWER:\n{answer}"}])
    claims = r.parsed_output.claims if r.parsed_output else []
    return (sum(c.supported for c in claims) / len(claims) if claims else None), claims, r.usage


def judge_scores(client, question, answer, reference):
    r = client.messages.parse(
        model=JUDGE, max_tokens=4000, output_format=Scores, output_config={"effort": "low"},
        system="Grade an answer to a question about IPCC reports. relevancy (0-4): 4 = fully addresses the question, "
               "0 = off-topic or refuses. completeness (0-2) against the REFERENCE passage the question was written from: "
               "2 = the answer contains its key information, 1 = part of it, 0 = none. Extra correct detail is fine.",
        messages=[{"role": "user", "content": f"QUESTION: {question}\n\nREFERENCE:\n{reference}\n\nANSWER:\n{answer}"}])
    return r.parsed_output, r.usage


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", default=str(EVAL_DIR / "questions_agent.csv"))
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--tag", default="syr")
    args = ap.parse_args()

    qs = pd.read_csv(args.questions)
    if args.limit:
        qs = qs.head(args.limit)
    agent = IPCCAgent(model=args.model)
    client = anthropic.Anthropic()

    def run(q):
        t0 = time.time()
        res = agent.ask(q.question)
        latency = time.time() - t0
        faith, claims, u1 = judge_faithfulness(client, res.answer, res.contexts)
        scores, u2 = judge_scores(client, q.question, res.answer, q.reference_text)
        p_in, p_out = PRICES.get(args.model, (4, 20))
        cost = (res.usage["input"] * p_in + res.usage["cache_write"] * p_in * 1.25 + res.usage["cache_read"] * p_in * 0.1
                + res.usage["output"] * p_out) / 1e6
        return {"qid": q.qid, "qtype": q.qtype, "question": q.question, "answer": res.answer,
                "faithfulness": faith, "relevancy": scores.relevancy / 4 if scores else None,
                "completeness": scores.completeness / 2 if scores else None,
                "cited": bool(re.search(r"\[[^\]]*(SYR|WGI|WGII|WGIII)[^\]]*\]", res.answer)),
                "unsupported": json.dumps([c.claim for c in claims if not c.supported]),
                "tool_calls": len(res.tool_calls), "tools": json.dumps([t["tool"] for t in res.tool_calls]),
                "turns": res.usage["turns"], "latency_s": round(latency, 1), "agent_cost_usd": round(cost, 4)}

    # the agent shares one DB connection: run questions sequentially, judges in parallel threads is not needed
    rows = []
    for q in qs.itertuples():
        try:
            rows.append(run(q))
            r = rows[-1]
            print(f"{q.qid} faith={r['faithfulness']} rel={r['relevancy']} compl={r['completeness']} "
                  f"tools={r['tool_calls']} {r['latency_s']}s ${r['agent_cost_usd']}", flush=True)
        except Exception as e:
            print(f"{q.qid} FAILED: {type(e).__name__}: {e}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(EVAL_DIR / f"agent_{args.tag}_results.csv", index=False)
    summary = df[["faithfulness", "relevancy", "completeness", "cited", "tool_calls", "latency_s", "agent_cost_usd"]].mean()
    print("\nMEAN\n" + summary.round(3).to_string())
    print("\nBY TYPE\n" + df.groupby("qtype")[["faithfulness", "relevancy", "completeness"]].mean().round(3).to_string())
    print(f"\ntotal agent cost ${df.agent_cost_usd.sum():.2f} for {len(df)} questions")


if __name__ == "__main__":
    main()
