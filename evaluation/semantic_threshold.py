"""Calibrate the semantic cache threshold (L2) with the e5-large query embeddings. No LLM calls.

    python evaluation/semantic_threshold.py

- paraphrases: same question, different words -> should be a cache hit (similarity above the threshold)
- near misses: same topic, different answer (scenario, year, region, report) -> must NOT hit
- eval set: all pairs of distinct evaluation questions -> must not hit
"""
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from ipcc_rag.cache import key_terms  # noqa: E402
from ipcc_rag.retrieval import Embedder  # noqa: E402

PARAPHRASES = [
    ("How much has the world warmed since pre-industrial times?", "How much warmer is the Earth now compared to pre-industrial levels?"),
    ("How much has the world warmed since pre-industrial times?", "What is the global warming observed since 1850-1900?"),
    ("What causes sea level rise?", "Why is the sea level rising?"),
    ("Is climate change caused by humans?", "Are humans responsible for climate change?"),
    ("What is the remaining carbon budget for 1.5°C?", "How much CO2 can still be emitted to limit warming to 1.5°C?"),
    ("How do heatwaves affect human health?", "What are the health impacts of heatwaves?"),
    ("What are the main mitigation options in the energy sector?", "Which options can reduce emissions from energy?"),
    ("Will the Arctic be ice-free in summer?", "Is the Arctic Ocean going to lose all its summer sea ice?"),
    ("What is climate adaptation?", "What does adaptation to climate change mean?"),
    ("How fast is sea level rising?", "What is the current rate of sea level rise?"),
    ("What are tipping points in the climate system?", "Which climate tipping points does the IPCC describe?"),
    ("How does climate change affect food security?", "What is the impact of climate change on food security?"),
    ("When must global emissions peak to limit warming to 1.5°C?", "By when should emissions peak for 1.5°C pathways?"),
    ("What is the role of methane in global warming?", "How does methane contribute to global warming?"),
    ("How much does solar energy cost now?", "What is the current cost of solar power?"),
    ("Which regions are most vulnerable to climate change?", "Where are people most vulnerable to climate change?"),
]

NEAR_MISSES = [
    ("What is the projected sea level rise by 2100 under SSP1-2.6?", "What is the projected sea level rise by 2100 under SSP5-8.5?"),
    ("What is the projected sea level rise by 2050?", "What is the projected sea level rise by 2100?"),
    ("What is the remaining carbon budget for 1.5°C?", "What is the remaining carbon budget for 2°C?"),
    ("How much will global temperature rise under SSP1-1.9?", "How much will global temperature rise under SSP3-7.0?"),
    ("What are the impacts of climate change in Africa?", "What are the impacts of climate change in Europe?"),
    ("How do heatwaves affect human health?", "How do floods affect human health?"),
    ("What are the main mitigation options in the energy sector?", "What are the main mitigation options in agriculture?"),
    ("How much have CO2 emissions grown since 2010?", "How much have methane emissions grown since 2010?"),
    ("What is the likely range of equilibrium climate sensitivity?", "What is the likely range of transient climate response?"),
    ("What did WGI conclude about extreme heat?", "What did WGII conclude about extreme heat?"),
    ("How much global warming has occurred over land?", "How much global warming has occurred over the ocean?"),
    ("What are the risks at 1.5°C of warming?", "What are the risks at 3°C of warming?"),
    ("How do emissions need to change by 2030?", "How do emissions need to change by 2050?"),
    ("What are the benefits of adaptation?", "What are the limits of adaptation?"),
    ("How will precipitation change in the tropics?", "How will precipitation change at high latitudes?"),
    ("Is the Atlantic overturning circulation (AMOC) going to weaken?", "Is the Atlantic overturning circulation (AMOC) going to collapse before 2100?"),
]


def main():
    emb = Embedder("e5-large", threads=8)
    sim = lambda pairs: np.array([float(a @ b) for a, b in
                                  zip(emb.queries([p[0] for p in pairs]), emb.queries([p[1] for p in pairs]))])
    para, near = sim(PARAPHRASES), sim(NEAR_MISSES)

    qs = pd.read_csv(ROOT / "output" / "eval" / "questions.csv").query("keep").question.drop_duplicates().tolist()
    Q = emb.queries(qs)
    S = Q @ Q.T
    pairs = list(itertools.combinations(range(len(qs)), 2))
    distinct = np.array([S[i, j] for i, j in pairs])
    same_keys = lambda ps: np.array([key_terms(a) == key_terms(b) for a, b in ps])
    para_k, near_k = same_keys(PARAPHRASES), same_keys(NEAR_MISSES)
    dist_k = same_keys([(qs[i], qs[j]) for i, j in pairs])

    describe = lambda name, x: print(f"{name:<22} n={len(x):<5} min {x.min():.3f}  median {np.median(x):.3f}  max {x.max():.3f}")
    describe("paraphrases", para)
    describe("near misses", near)
    describe("distinct eval pairs", distinct)
    print("\n           similarity only                 + key-term guard")
    print("threshold  paraphrase near-miss distinct   paraphrase near-miss distinct")
    for t in (0.90, 0.92, 0.93, 0.94, 0.95, 0.96, 0.97, 0.98):
        print(f"  {t:.2f}      {(para >= t).mean():6.0%} {(near >= t).mean():9.0%} {(distinct >= t).sum():8}"
              f"      {((para >= t) & para_k).mean():6.0%} {((near >= t) & near_k).mean():9.0%} {((distinct >= t) & dist_k).sum():8}")
    print("\nnear misses above 0.93:")
    for (a, b), s in sorted(zip(NEAR_MISSES, near), key=lambda x: -x[1]):
        if s >= 0.93:
            print(f"  {s:.3f}  {'guarded' if key_terms(a) != key_terms(b) else 'PASSES '}  {a}  |  {b}")
    print("\nparaphrases below 0.95:")
    for (a, b), s in sorted(zip(PARAPHRASES, para), key=lambda x: x[1]):
        if s < 0.95:
            print(f"  {s:.3f}  {a}  |  {b}")


if __name__ == "__main__":
    main()
