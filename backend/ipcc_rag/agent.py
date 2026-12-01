"""IPCC AR6 agent: Claude with tools over the Postgres knowledge base (Messages API + SDK tool runner).

    agent = IPCCAgent()                     # connects to Postgres, loads the query embedder
    result = agent.ask("How much has the world warmed since pre-industrial times?")
    result.answer, result.contexts, result.tool_calls, result.usage

Tools: search, get_section, get_figure, get_table, follow_ref, run_sql.
Every tool output is recorded in `contexts`, so answers can be checked for faithfulness.

Caching (ipcc_rag.cache, optional): ask() checks L1 exact then L2 semantic before running; the search tool
goes through L3 retrieval; every Claude call goes through L4. The loop below is a plain Messages API tool
loop (instead of the SDK tool runner) so that each Claude request can be looked up before it is sent.
"""
import json
import os
from dataclasses import dataclass, field

import anthropic
from anthropic import beta_tool
from anthropic.types.beta import BetaMessage

from . import db, guard, llm
from .cache import Cache
from .retrieval import Embedder

MODEL = "claude-haiku-5-5"
SYSTEM = """You answer questions about the IPCC Sixth Assessment Report (AR6): the Synthesis Report (SYR) and the \
Working Group reports (WGI physical science, WGII impacts/adaptation/vulnerability, WGIII mitigation).

How to work:
- Answer only from what the tools return, never from your own background knowledge. If the reports don't cover \
the question, say so.
- Start with `search`. Summaries (SYR, SPM, TS) give the assessed headline findings; chapters give detail and numbers.
- Follow references such as {WGI SPM A.1} or "Section 3.3.1" with `follow_ref` when the detail matters.
- For tables use `get_table` (or `run_sql` on table_cells for precise values).
- Keep IPCC calibrated language exactly (e.g. *high confidence*, *very likely*) and give numbers with units and ranges.

Figures:
- Every figure you open with `get_figure` is displayed to the reader below your answer. When a figure shows what \
the question asks about (or the reader asks for one), open the one or two most relevant figures; don't open \
figures you would not want shown. Don't write image links or file names: the figures appear on their own.

Answer format (the reader wants a short answer):
- At most about 120 words. Start with a one- or two-sentence direct answer, then at most three short bullets with \
the key supporting numbers. No headings, no background the question did not ask for.
- Cite every finding inline as [report, location, p. printed page], e.g. [WGI, SPM A.1, p. 4] or [SYR, Figure SPM.1, p. 7].
"""


@dataclass
class Result:
    answer: str
    contexts: list = field(default_factory=list)       # text returned by tools (for faithfulness checks)
    chunk_ids: list = field(default_factory=list)      # chunks returned by search
    tool_calls: list = field(default_factory=list)
    figure_ids: list = field(default_factory=list)     # figures opened with get_figure (shown below the answer)
    usage: dict = field(default_factory=dict)
    cache: str | None = None                            # "exact" | "semantic" when served from L1 / L2
    cached_question: str | None = None                  # the past question whose answer was reused
    similarity: float | None = None                     # L2 cosine similarity
    verified: bool | None = None                        # answer passed the citation check (guard.verify_answer)
    checks: dict = field(default_factory=dict)          # {"citations": n, "supported": k, "unsupported": [...]}
    notices: list = field(default_factory=list)         # messages for the reader (personal data removed, ...)
    blocked: str | None = None                          # "off_topic" | "unverified" when no answer is shown


NO_ANSWER = ("I could not find a well-supported answer to this question in the AR6 reports. "
             "Try rephrasing it, or use Search passages to look at the reports directly.")
OFF_TOPIC = ("This service only answers questions about the IPCC Sixth Assessment Report: climate science, "
             "impacts, adaptation and mitigation. Please ask a question on those topics.")
PII_NOTICE = "Personal data ({kinds}) was removed from your question before processing. It was not stored."


def search_chunks(conn, embedder: Embedder, query, reports=None, kinds=None, k=8, cache: Cache | None = None):
    """Dense search through the L3 retrieval cache: [{"chunk_id", "score"}] in rank order."""
    if cache and (hits := cache.get_retrieval(embedder.key, query, reports, kinds, k)) is not None:
        return hits
    qvec = embedder.queries([query])[0]
    hits = [{"chunk_id": r["chunk_id"], "score": float(r["score"])}
            for r in db.search_dense(conn, qvec, k=k, reports=reports, kinds=kinds)]
    if cache:
        cache.put_retrieval(embedder.key, query, reports, kinds, k, hits)
    return hits


def _short(row, n=1500):
    return {k: (v[:n] + "…" if isinstance(v, str) and len(v) > n else v) for k, v in row.items() if v not in (None, [], "")}


class IPCCAgent:
    """One instance per process. Scripts use its own connection; the API passes one connection per request."""

    def __init__(self, model=MODEL, embed_model="e5-large", cache_dir=None, effort="medium",
                 embedder: Embedder | None = None, conn=None, cache: Cache | None = None,
                 agent_db_url: str | None = None, topic_check: bool = True, provider: str = "anthropic"):
        self.provider = provider
        self.client = llm.make_client(provider)
        self.cache = cache
        self._conn = conn
        self.agent_db_url = agent_db_url or os.environ.get("IPCC_AGENT_DATABASE_URL", db.DEFAULT_AGENT_URL)
        self.topic_check = topic_check
        threads = int(os.environ.get("IPCC_THREADS", 4))
        self.embedder = embedder or Embedder(embed_model, cache_dir, threads=threads)
        self.model, self.effort = model, effort

    @property
    def conn(self):
        if self._conn is None:
            self._conn = db.connect()
            try:                                             # scripts: make sure run_sql has its role
                db.ensure_agent_role(self._conn, self.agent_db_url)
            except Exception:
                pass
        return self._conn

    def _tools(self, trace: Result, conn, cache: Cache | None):
        embedder = self.embedder

        def record(name, args, out):
            text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
            trace.tool_calls.append({"tool": name, "args": args})
            trace.contexts.append(text)
            return text

        @beta_tool
        def search(query: str, reports: list[str] | None = None, kind: str | None = None, k: int = 8) -> str:
            """Semantic search over the AR6 reports. Returns the best passages with their
            report, section path and printed page.

            Args:
                query: what to look for, in natural language or with exact terms (e.g. "SSP5-8.5 sea level rise 2100").
                reports: restrict to some reports: any of "SYR", "WGI", "WGII", "WGIII".
                kind: restrict to "text", "figure" or "table" passages.
                k: number of passages to return (max 15).
            """
            hits = search_chunks(conn, embedder, query, reports or None, [kind] if kind else None, min(k, 15), cache)
            ids = [h["chunk_id"] for h in hits]
            rows = db.fetch_chunks(conn, ids)
            trace.chunk_ids += ids
            out = [_short({"chunk_id": r["chunk_id"], "report": r["report"], "where": r["context"],
                           "page": r["page_printed"], "kind": r["kind"], "text": r["text"],
                           "section_id": r["section_id"], "figure_id": r["figure_id"], "table_id": r["table_id"],
                           "references": r["cross_refs"][:8]}) for r in rows]
            return record("search", {"query": query, "reports": reports, "kind": kind}, out)

        @beta_tool
        def get_section(section_id: str) -> str:
            """Full text of a section (or headline statement) with its path and sub-section titles.

            Args:
                section_id: a section_id returned by search or follow_ref.
            """
            out = db.get_section(conn, section_id) or {"error": "unknown section_id"}
            return record("get_section", {"section_id": section_id}, _short(out, 6000))

        @beta_tool
        def get_figure(figure_id: str | None = None, report: str | None = None, number: str | None = None) -> str:
            """A figure's caption, description, key findings, scenarios and regions.

            Args:
                figure_id: a figure_id from search results, or
                report: report of the figure ("SYR", "WGI", "WGII", "WGIII"), with
                number: the figure number, e.g. "SPM.1", "2.5", "TS.3".
            """
            f = db.get_figure(conn, figure_id, report, number)
            keep = ("figure_id", "report", "label", "caption", "page_printed", "figure_type", "description",
                    "key_findings", "scenarios", "regions", "variables", "time_period", "image_paths")
            out = _short({k: f[k] for k in keep if k in f}, 4000) if f else {"error": "figure not found"}
            if f and f["figure_id"] not in trace.figure_ids:
                trace.figure_ids.append(f["figure_id"])
            return record("get_figure", {"figure_id": figure_id, "report": report, "number": number}, out)

        @beta_tool
        def get_table(table_id: str | None = None, report: str | None = None, number: str | None = None) -> str:
            """A table's caption and content (Markdown).

            Args:
                table_id: a table_id from search results, or
                report: report of the table, with
                number: the table number, e.g. "SPM.1", "3.1".
            """
            t = db.get_table(conn, table_id, report, number)
            out = _short({k: t[k] for k in ("table_id", "report", "label", "caption", "page_printed", "markdown")}, 8000) \
                if t else {"error": "table not found"}
            return record("get_table", {"table_id": table_id, "report": report, "number": number}, out)

        @beta_tool
        def follow_ref(ref: str, report: str = "SYR") -> str:
            """Open a cross-reference: a section, SPM statement, box, figure or table.

            Args:
                ref: e.g. "WGI SPM A.1", "WGII 4.2.3", "WGIII Figure SPM.5", "Box TS.4", "3.3.1".
                report: report to use when ref has none (the report of the passage that cited it).
            """
            out = db.follow_ref(conn, ref, default_report=report)
            return record("follow_ref", {"ref": ref, "report": report}, _short(out, 6000))

        @beta_tool
        def run_sql(sql: str) -> str:
            """Read-only SQL (Postgres) for precise lookups, e.g. values in table_cells.
            Tables: documents(doc_id, report, kind, title), sections(section_id, doc_id, number, title, path),
            figures(figure_id, doc_id, number, caption, description), tables(table_id, doc_id, number, caption, markdown),
            table_cells(table_id, row, col, text, is_col_header, is_row_header), chunks(chunk_id, report, kind, text).

            Args:
                sql: a single SELECT statement (max 50 rows returned).
            """
            return record("run_sql", {"sql": sql}, db.run_sql(self.agent_db_url, sql))

        return [search, get_section, get_figure, get_table, follow_ref, run_sql]

    def ask(self, question, max_iterations=10, conn=None, use_cache=True):
        """Scrub personal data -> answer caches -> on-topic check -> agent -> citation check -> cache.
        A question that contained personal data skips every cache layer (nothing about it is stored)."""
        question, pii = guard.scrub_pii(question)
        notices = [PII_NOTICE.format(kinds=", ".join(k.lower() for k in pii))] if pii else []
        cache = self.cache if use_cache and not pii else None
        qvec = None
        if cache:
            if (hit := cache.get_answer(question, self.model)) is not None and hit.get("verified"):
                return self._from_cache(hit, "exact")
            qvec = self.embedder.queries([question])[0]
            if (hit := cache.get_similar_answer(question, qvec, self.model)) is not None and hit.get("verified"):
                return self._from_cache(hit, "semantic")

        if self.topic_check and not self._on_topic(question, cache):
            return Result(answer=OFF_TOPIC, notices=notices, blocked="off_topic", verified=False)

        trace = self._run(question, max_iterations, conn or self.conn, cache)
        v = guard.verify_answer(trace.answer, trace.contexts)
        trace.verified, trace.notices = v.ok, notices
        trace.checks = {"citations": v.citations, "supported": v.supported, "unsupported": v.unsupported}
        if not v.ok:
            trace.answer, trace.blocked, trace.figure_ids = NO_ANSWER, "unverified", []
        elif cache:
            cache.put_answer(question, self.model, {"answer": trace.answer, "chunk_ids": trace.chunk_ids,
                                                    "figure_ids": trace.figure_ids, "tool_calls": trace.tool_calls,
                                                    "usage": trace.usage, "checks": trace.checks,
                                                    "verified": True}, qvec)
        return trace

    def _on_topic(self, question, cache: Cache | None) -> bool:
        """Cheap screen before the agent runs (fails open: an error here never blocks a question)."""
        usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "llm_cache_hits": 0}
        try:
            verdict = guard.parse_topic(self._create(guard.topic_params(question, self.model), cache, usage))
        except anthropic.APIError:
            return True
        return verdict is not False

    @staticmethod
    def _from_cache(hit, layer):
        return Result(answer=hit["answer"], chunk_ids=hit.get("chunk_ids", []), figure_ids=hit.get("figure_ids", []),
                      tool_calls=hit.get("tool_calls", []), usage={}, cache=layer, cached_question=hit.get("question"),
                      similarity=hit.get("similarity"), verified=True, checks=hit.get("checks", {}))

    def _create(self, params, cache: Cache | None, usage):
        """One Claude call through the L4 cache."""
        if cache and (hit := cache.get_llm(params)) is not None:
            usage["llm_cache_hits"] += 1
            return BetaMessage.model_validate(hit)
        message = self.client.beta.messages.create(**params)
        if cache and message.stop_reason in ("end_turn", "tool_use"):
            cache.put_llm(params, message.model_dump(mode="json"))
        u = message.usage
        usage["input"] += u.input_tokens
        usage["output"] += u.output_tokens
        usage["cache_read"] += u.cache_read_input_tokens or 0
        usage["cache_write"] += u.cache_creation_input_tokens or 0
        return message

    def _run(self, question, max_iterations, conn, cache: Cache | None):
        trace = Result(answer="")
        tools = self._tools(trace, conn, cache)
        by_name = {t.name: t for t in tools}
        fallbacks = llm.supports_server_fallbacks(self.provider) and "haiku" not in self.model
        extra = {} if not fallbacks else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        base = dict(model=self.model, max_tokens=16000, system=SYSTEM, tools=[t.to_dict() for t in tools],
                    output_config=llm.output_config(self.model, self.effort), cache_control={"type": "ephemeral"}, **extra)
        messages = [{"role": "user", "content": question}]
        usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "turns": 0, "llm_cache_hits": 0}
        message = None
        for _ in range(max_iterations):
            message = self._create({**base, "messages": messages}, cache, usage)
            usage["turns"] += 1
            messages.append({"role": "assistant",
                             "content": [b.model_dump(mode="json", exclude_none=True) for b in message.content]})
            if message.stop_reason != "tool_use":
                break
            results = []
            for block in message.content:
                if block.type != "tool_use":
                    continue
                try:
                    out, err = by_name[block.name].call(block.input), False
                except Exception as e:                       # the model sees the error and can retry
                    out, err = f"Error: {type(e).__name__}: {e}", True
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": out, "is_error": err})
            messages.append({"role": "user", "content": results})
        if message is not None and message.stop_reason == "refusal":
            trace.answer = "[declined by the model]"
        else:
            trace.answer = "\n".join(b.text for b in (message.content if message else []) if b.type == "text")
        trace.usage = usage
        return trace
