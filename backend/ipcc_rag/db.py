"""Postgres access for IPCC_RAG: dense search (pgvector HNSW) and navigation tools.

Connection: IPCC_DATABASE_URL, default = the local docker-compose database.
The agent's free-form SQL (run_sql) uses a separate role, IPCC_AGENT_DATABASE_URL: SELECT on a few tables only.
"""
import os
import re

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

DEFAULT_URL = "postgresql://ipcc:ipcc@localhost:5433/ipcc"
DEFAULT_AGENT_URL = "postgresql://ipcc_agent:ipcc_agent@localhost:5433/ipcc"
AGENT_TABLES = ("documents", "sections", "figures", "tables", "table_cells", "chunks")
CHUNK_COLS = ("chunk_id, doc_id, report, kind, section_id, figure_id, table_id, page_start, page_end, "
              "page_printed, context, text, confidence_terms, figure_ids, table_ids, cross_refs")


def connect(url=None, **kw):
    return psycopg.connect(url or os.environ.get("IPCC_DATABASE_URL", DEFAULT_URL), row_factory=dict_row,
                           autocommit=True, **kw)


def corpus_version(conn) -> str:
    """Short hash of the loaded documents: changes whenever a unit is (re)loaded. Used in every cache key."""
    with conn.cursor() as cur:
        cur.execute("SELECT left(md5(coalesce(string_agg(doc_id || ':' || coalesce(processed_at::text, ''), ','"
                    " ORDER BY doc_id), '')), 12) AS v FROM documents")
        return cur.fetchone()["v"]


def vec_literal(v):
    return "[" + ",".join(f"{float(x):.6f}" for x in v) + "]"


def _filters(reports=None, kinds=None, doc_ids=None):
    where, params = [], {}
    if reports:
        where.append("report = ANY(%(reports)s)"); params["reports"] = list(reports)
    if kinds:
        where.append("kind = ANY(%(kinds)s)"); params["kinds"] = list(kinds)
    if doc_ids:
        where.append("doc_id = ANY(%(doc_ids)s)"); params["doc_ids"] = list(doc_ids)
    return (" AND ".join(where) or "TRUE"), params


# --- search ------------------------------------------------------------------------------------------
def search_dense(conn, qvec, k=50, ef_search=100, **filters):
    where, params = _filters(**filters)
    params.update(q=vec_literal(qvec), k=k)
    with conn.cursor() as cur:
        cur.execute(f"SET hnsw.ef_search = {int(max(ef_search, k))}")
        cur.execute(f"""SELECT chunk_id, 1 - (embedding <=> %(q)s::vector) AS score FROM chunks
                        WHERE {where} ORDER BY embedding <=> %(q)s::vector LIMIT %(k)s""", params)
        return cur.fetchall()


def fetch_chunks(conn, chunk_ids):
    with conn.cursor() as cur:
        cur.execute(f"SELECT {CHUNK_COLS} FROM chunks WHERE chunk_id = ANY(%s)", (list(chunk_ids),))
        rows = {r["chunk_id"]: r for r in cur.fetchall()}
    return [rows[c] for c in chunk_ids if c in rows]


# --- navigation --------------------------------------------------------------------------------------
def get_section(conn, section_id, max_chars=6000):
    """Section with its path, its own text, and its sub-sections (titles only)."""
    with conn.cursor() as cur:
        cur.execute("""SELECT s.section_id, s.doc_id, d.report, s.number, s.title, s.kind, s.path, s.page_start
                       FROM sections s JOIN documents d USING (doc_id) WHERE s.section_id = %s""", (section_id,))
        sec = cur.fetchone()
        if not sec:
            return None
        cur.execute("SELECT text, page_printed FROM elements WHERE section_id = %s ORDER BY seq", (section_id,))
        text, used = [], 0
        for r in cur.fetchall():
            if used + len(r["text"]) > max_chars:
                text.append("[...]"); break
            text.append(r["text"]); used += len(r["text"])
        cur.execute("""SELECT section_id, number, title FROM sections WHERE parent_id = %s ORDER BY seq LIMIT 40""",
                    (section_id,))
        sec["text"] = "\n".join(text)
        sec["subsections"] = cur.fetchall()
        return sec


def get_figure(conn, figure_id=None, report=None, number=None):
    with conn.cursor() as cur:
        if figure_id:
            cur.execute("SELECT f.*, d.report FROM figures f JOIN documents d USING (doc_id) WHERE figure_id = %s", (figure_id,))
        else:
            cur.execute("""SELECT f.*, d.report FROM figures f JOIN documents d USING (doc_id)
                           WHERE d.report = %s AND f.number = %s LIMIT 1""", (report, number))
        return cur.fetchone()


def get_table(conn, table_id=None, report=None, number=None):
    with conn.cursor() as cur:
        if table_id:
            cur.execute("SELECT t.*, d.report FROM tables t JOIN documents d USING (doc_id) WHERE table_id = %s", (table_id,))
        else:
            cur.execute("""SELECT t.*, d.report FROM tables t JOIN documents d USING (doc_id)
                           WHERE d.report = %s AND t.number = %s LIMIT 1""", (report, number))
        return cur.fetchone()


REF = re.compile(r"^(?:(WGIII|WGII|WGI|SYR)\s+)?(?:(SPM|TS)\s+)?(?:(Figure|Table|Box|Cross-Chapter Box|Section)\s+)?"
                 r"([A-Za-z]{0,5}\.?\d+(?:\.\d+)*|[A-F](?:\.\d+)*)$")


def follow_ref(conn, ref, default_report="SYR"):
    """Resolve an IPCC reference ('WGI SPM A.1', 'WGII Figure 2.5', 'Box TS.4', '3.3.1') to a section/figure/table."""
    m = REF.match(ref.strip().strip("{}"))
    if not m:
        return {"error": f"cannot parse reference {ref!r}; expected e.g. 'WGI SPM A.1', 'WGII Figure 2.5', 'WGIII 3.4'"}
    report, part, kind, number = m[1] or default_report, m[2], (m[3] or "Section").split()[-1], m[4]
    if kind == "Figure":
        f = get_figure(conn, report=report, number=number)
        return {"type": "figure", **f} if f else {"error": f"{report} Figure {number} not found"}
    if kind == "Table":
        t = get_table(conn, report=report, number=number)
        return {"type": "table", **t} if t else {"error": f"{report} Table {number} not found"}
    with conn.cursor() as cur:
        if kind == "Box":
            cur.execute("""SELECT s.section_id FROM sections s JOIN documents d USING (doc_id)
                           WHERE d.report = %s AND s.kind = 'box' AND s.number ~* %s ORDER BY s.seq LIMIT 1""",
                        (report, rf"box\s*\.?\s*{re.escape(number)}$"))
        else:
            spm = part == "SPM" or (number[0].isalpha() and not number.startswith(("TS", "Atlas")))
            cur.execute("""SELECT s.section_id FROM sections s JOIN documents d USING (doc_id)
                           WHERE d.report = %s AND s.number = %s AND (%s = false OR s.part = 'SPM')
                           ORDER BY (s.kind = 'section') DESC, s.seq LIMIT 1""", (report, number, spm))
        row = cur.fetchone()
    if not row:
        return {"error": f"{ref} not found (report {report} may not be loaded)"}
    return {"type": "section", **get_section(conn, row["section_id"])}


def ensure_agent_role(conn, agent_url=None):
    """Create or update the agent's role (idempotent; needs an admin connection): login, no superuser, read-only
    by default, 5 s statement timeout, SELECT on AGENT_TABLES only. The password comes from agent_url."""
    from psycopg import sql
    info = conninfo_to_dict(agent_url or os.environ.get("IPCC_AGENT_DATABASE_URL", DEFAULT_AGENT_URL))
    role, password = sql.Identifier(info["user"]), sql.Literal(info.get("password") or "")
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (info["user"],))
        verb = "ALTER" if cur.fetchone() else "CREATE"
        cur.execute(sql.SQL(verb + " ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                            " CONNECTION LIMIT 10 PASSWORD {}").format(role, password))
        cur.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(role))
        cur.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(role))
        cur.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(role))
        cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
        cur.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(
            sql.SQL(", ").join(sql.Identifier(t) for t in AGENT_TABLES), role))


def run_sql(agent_url, sql, max_rows=50, timeout_ms=5000):
    """The agent's free-form SQL. Defences, each sufficient against writes on its own:
    a role with SELECT on AGENT_TABLES only (ensure_agent_role), a READ ONLY transaction, and a prepared
    statement, which Postgres refuses to run with more than one command (so no '...; COMMIT; DROP ...').
    It also refuses to run as a superuser, in case the agent URL is misconfigured."""
    if not re.match(r"^\s*(SELECT|WITH)\b", sql, re.I):
        return {"error": "only SELECT queries are allowed"}
    try:
        ro = psycopg.connect(agent_url, row_factory=dict_row, connect_timeout=5)
    except psycopg.Error as e:
        return {"error": f"sql tool unavailable: {type(e).__name__}"}
    with ro:
        with ro.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            cur.execute("SELECT current_setting('is_superuser') = 'on' AS su")
            if cur.fetchone()["su"]:
                return {"error": "sql tool misconfigured: refusing to run as a superuser"}
            try:
                cur.execute(sql, prepare=True)
                rows = cur.fetchmany(max_rows)
            except psycopg.Error as e:
                return {"error": str(e).strip()}
        ro.rollback()
    return {"rows": rows, "truncated": len(rows) == max_rows}


# --- global link resolution (after loading several documents) --------------------------------------
RESOLVE_SQL = [
    # sections by (report, number); SPM letter numbers only match SPM sections
    """UPDATE edges e SET dst_id = x.section_id FROM (
         SELECT DISTINCT ON (d.report, s.number, s.part = 'SPM') d.report, s.number, s.part = 'SPM' AS is_spm, s.section_id
         FROM sections s JOIN documents d USING (doc_id)
         WHERE s.number IS NOT NULL AND s.kind IN ('section', 'statement')
         ORDER BY d.report, s.number, s.part = 'SPM', (s.kind = 'section') DESC, s.seq) x
       WHERE e.dst_id IS NULL AND e.dst_kind = 'section' AND x.report = e.dst_report AND x.number = e.dst_number
         AND x.is_spm = (coalesce(e.dst_part, '') = 'SPM' OR (e.dst_number ~ '^[A-F]' ))""",
    """UPDATE edges e SET dst_id = x.figure_id FROM (
         SELECT DISTINCT ON (d.report, f.number) d.report, f.number, f.figure_id
         FROM figures f JOIN documents d USING (doc_id) WHERE f.number IS NOT NULL ORDER BY d.report, f.number, f.figure_id) x
       WHERE e.dst_id IS NULL AND e.dst_kind = 'figure' AND x.report = e.dst_report AND x.number = e.dst_number""",
    """UPDATE edges e SET dst_id = x.table_id FROM (
         SELECT DISTINCT ON (d.report, t.number) d.report, t.number, t.table_id
         FROM tables t JOIN documents d USING (doc_id) WHERE t.number IS NOT NULL ORDER BY d.report, t.number, t.table_id) x
       WHERE e.dst_id IS NULL AND e.dst_kind = 'table' AND x.report = e.dst_report AND x.number = e.dst_number""",
    """UPDATE edges e SET dst_id = x.section_id FROM (
         SELECT DISTINCT ON (d.report, substring(s.number from '([A-Za-z]*\\.?\\d+(?:\\.\\d+)?)\\s*$'))
                d.report, substring(s.number from '([A-Za-z]*\\.?\\d+(?:\\.\\d+)?)\\s*$') AS num, s.section_id
         FROM sections s JOIN documents d USING (doc_id) WHERE s.kind = 'box' AND s.number IS NOT NULL
         ORDER BY 1, 2, s.seq) x
       WHERE e.dst_id IS NULL AND e.dst_kind = 'box' AND x.report = e.dst_report AND x.num = e.dst_number""",
]


def resolve_edges(conn):
    with conn.cursor() as cur:
        for sql in RESOLVE_SQL:
            cur.execute(sql)
        cur.execute("""SELECT edge_type, count(*) AS n, count(dst_id) AS resolved FROM edges GROUP BY 1 ORDER BY 2 DESC""")
        return cur.fetchall()
