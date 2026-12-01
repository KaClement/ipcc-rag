"""LLM relevance judgments (Claude Haiku), cached on disk.

Grades: 2 = the passage answers the question, 1 = on-topic / partial, 0 = not relevant.
Judgments are keyed by (question text, passage text), so they stay valid when chunk ids change
(re-chunking, more documents) and every (question, passage) pair is paid for once.
"""
import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

import anthropic
from pydantic import BaseModel

JUDGE_MODEL = "claude-haiku-5-5"
PRICE_IN, PRICE_OUT = 0.10 / 1e6, 0.50 / 1e6

SYSTEM = (
    "You grade search results for questions about the IPCC Sixth Assessment Report (AR6). "
    "Grade 2: the passage answers the question, it contains the key information asked for. "
    "Grade 1: the passage is on the topic and gives part of the answer or useful context, but not the key information. "
    "Grade 0: the passage does not help answer the question. "
    "Judge only from the passage text; a passage from another part of the report that states the same finding counts."
)


class Grade(BaseModel):
    grade: Literal[0, 1, 2]


class Judge:
    def __init__(self, cache_path: Path, workers=8):
        self.client = anthropic.Anthropic()
        self.cache_path = cache_path
        self.cache = {}
        if cache_path.exists():
            for line in cache_path.read_text().splitlines():
                r = json.loads(line)
                self.cache[r["key"]] = r["grade"]
        self.lock = threading.Lock()
        self.workers = workers
        self.usage = [0, 0]

    @staticmethod
    def key(question, passage):
        return hashlib.sha1((question + "\x00" + passage).encode()).hexdigest()

    def _grade(self, question, context, passage):
        r = self.client.messages.parse(
            model=JUDGE_MODEL, max_tokens=2000, system=SYSTEM,
            messages=[{"role": "user", "content": f"Question: {question}\n\nPassage (from {context}):\n{passage[:4000]}"}],
            output_format=Grade, output_config={"effort": "low"},
        )
        with self.lock:
            self.usage[0] += r.usage.input_tokens
            self.usage[1] += r.usage.output_tokens
        if r.stop_reason == "refusal" or r.parsed_output is None:
            return 0
        return r.parsed_output.grade

    def grade_many(self, items):
        """items: list of (question, context, passage). Returns grades in the same order."""
        todo = {}
        for q, ctx, p in items:
            k = self.key(q, p)
            if k not in self.cache and k not in todo:
                todo[k] = (q, ctx, p)

        def work(kv):
            k, (q, ctx, p) = kv
            g = self._grade(q, ctx, p)
            with self.lock:
                self.cache[k] = g
                with self.cache_path.open("a") as f:
                    f.write(json.dumps({"key": k, "grade": g}) + "\n")

        if todo:
            with ThreadPoolExecutor(self.workers) as ex:
                list(ex.map(work, todo.items()))
        return [self.cache[self.key(q, p)] for q, _, p in items]

    def cost(self):
        return self.usage[0] * PRICE_IN + self.usage[1] * PRICE_OUT
