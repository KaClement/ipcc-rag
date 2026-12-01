"""IPCC AR6 agent: Claude with tools over the Postgres knowledge base (Messages API + SDK tool runner).

    agent = IPCCAgent()                     # connects to Postgres, loads the query embedder
    result = agent.ask("How much has the world warmed since pre-industrial times?")
    result.answer, result.contexts, result.tool_calls, result.usage

Tools: search, get_section, get_figure, get_table, follow_ref, run_sql.
Every tool output is recorded in `contexts`, so answers can be checked for faithfulness.
"""
import json
import os
from dataclasses import dataclass, field

import anthropic
from anthropic import beta_tool

from . import db
from .retrieval import Embedder

MODEL = "claude-opus-5-5"
SYSTEM = """You answer questions about the IPCC Sixth Assessment Report (AR6): the Synthesis Report (SYR) and the \
Working Group reports (WGI physical science, WGII impacts/adaptation/vulnerability, WGIII mitigation).

How to work:
- Use the tools; answer only from what they return. If the reports don't cover the question, say so.
- Start with `search`. Summaries (SYR, SPM, TS) give the assessed headline findings; chapters give detail and numbers.
- Follow references such as {WGI SPM A.1} or "Section 3.3.1" with `follow_ref` when the detail matters.
- For figures use `get_figure`; for tables `get_table` (or `run_sql` on table_cells for precise values).
- Keep IPCC calibrated language exactly (e.g. *high confidence*, *very likely*) and give numbers with units and ranges.

Answer format:
- Lead with the direct answer, then the supporting findings. Be concise.
- Cite every finding inline as [report, location, p. printed page], e.g. [WGI, SPM A.1, p. 4] or [SYR, Figure SPM.1, p. 7].
"""


@dataclass
class Result:
    answer: str
    contexts: list = field(default_factory=list)       # text returned by tools (for faithfulness checks)
    chunk_ids: list = field(default_factory=list)      # chunks returned by search
    tool_calls: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)


def _short(row, n=1500):
    return {k: (v[:n] + "…" if isinstance(v, str) and len(v) > n else v) for k, v in row.items() if v not in (None, [], "")}


class IPCCAgent:
    """One instance per process. Scripts use its own connection; the API passes one connection per request."""

    def __init__(self, model=MODEL, embed_model="e5-large", cache_dir=None, effort="medium",
                 embedder: Embedder | None = None, conn=None):
        self.client = anthropic.Anthropic()
        self._conn = conn
        threads = int(os.environ.get("IPCC_THREADS", 4))
        self.embedder = embedder or Embedder(embed_model, cache_dir, threads=threads)
        self.model, self.effort = model, effort

    @property
    def conn(self):
        if self._conn is None:
            self._conn = db.connect()
        return self._conn

    def _tools(self, trace: Result, conn):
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
            qvec = embedder.queries([query])[0]
            filters = {"reports": reports or None, "kinds": [kind] if kind else None}
            ids = [r["chunk_id"] for r in db.search_dense(conn, qvec, k=min(k, 15), **filters)]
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
            return record("run_sql", {"sql": sql}, db.run_sql(conn, sql))

        return [search, get_section, get_figure, get_table, follow_ref, run_sql]

    def ask(self, question, max_iterations=10, conn=None):
        trace = Result(answer="")
        extra = {} if "haiku" in self.model else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        runner = self.client.beta.messages.tool_runner(
            model=self.model, max_tokens=16000, system=SYSTEM, tools=self._tools(trace, conn or self.conn),
            messages=[{"role": "user", "content": question}], max_iterations=max_iterations,
            output_config={"effort": self.effort}, cache_control={"type": "ephemeral"}, **extra,
        )
        usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "turns": 0}
        final = None
        for message in runner:
            final = message
            u = message.usage
            usage["input"] += u.input_tokens
            usage["output"] += u.output_tokens
            usage["cache_read"] += u.cache_read_input_tokens or 0
            usage["cache_write"] += u.cache_creation_input_tokens or 0
            usage["turns"] += 1
        if final is not None and final.stop_reason == "refusal":
            trace.answer = "[declined by the model]"
        else:
            trace.answer = "\n".join(b.text for b in (final.content if final else []) if b.type == "text")
        trace.usage = usage
        return trace
