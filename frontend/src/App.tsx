import { useState, type FormEvent, type ReactNode } from "react";
import { ask, figureImage, search, REPORTS, type AskResponse, type Passage, type Report } from "./api";

type Mode = "ask" | "search";

const EXAMPLES = [
  "How much has the world warmed since pre-industrial times?",
  "What are the projected sea level rise ranges by 2100 under SSP1-2.6 and SSP5-8.5?",
  "Which mitigation options have the largest potential to reduce emissions by 2030?",
];

export default function App() {
  const [mode, setMode] = useState<Mode>("ask");
  return (
    <div className="page">
      <header>
        <h1>IPCC AR6 Explorer</h1>
        <p className="sub">Answers from the Sixth Assessment Report: SYR, WGI, WGII and WGIII, with citations.</p>
        <nav>
          <button className={mode === "ask" ? "tab on" : "tab"} onClick={() => setMode("ask")}>Ask</button>
          <button className={mode === "search" ? "tab on" : "tab"} onClick={() => setMode("search")}>Search passages</button>
        </nav>
      </header>
      <main>{mode === "ask" ? <AskView /> : <SearchView />}</main>
    </div>
  );
}

function AskView() {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<AskResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e?: FormEvent, q = question, noCache = false) {
    e?.preventDefault();
    if (q.trim().length < 2) return;
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      setResult(await ask(q.trim(), noCache));
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
    }
  }

  return (
    <section>
      <form onSubmit={submit} className="ask">
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && !e.shiftKey && submit(e)}
          placeholder="Ask a question about climate change…"
          rows={3}
        />
        <button type="submit" disabled={loading}>{loading ? "Researching…" : "Ask"}</button>
      </form>
      {!result && !loading && (
        <div className="examples">
          {EXAMPLES.map((q) => (
            <button key={q} onClick={() => { setQuestion(q); submit(undefined, q); }}>{q}</button>
          ))}
        </div>
      )}
      {loading && <p className="muted">The agent is searching the reports; this usually takes 10–30 s.</p>}
      {error && <p className="error">{error}</p>}
      {result && (
        <>
          {result.cache && (
            <div className="cached">
              <span className="tag">cached</span>
              {result.cache === "semantic"
                ? <>Answer reused from a similar question: “{result.cached_question}” (similarity {result.similarity?.toFixed(3)}).</>
                : <>Same question answered before.</>}
              <button className="link" onClick={() => submit(undefined, question, true)}>Ask again without cache</button>
            </div>
          )}
          <article className="answer">{renderAnswer(result.answer)}</article>
          <p className="muted small">
            {result.tool_calls.length} tool calls
            {result.cache ? "" : ` · ${result.usage.turns ?? "?"} turns`}
            {result.usage.llm_cache_hits ? ` · ${result.usage.llm_cache_hits} Claude calls from cache` : ""}
          </p>
          <h2>Sources</h2>
          <Passages items={result.sources} />
        </>
      )}
    </section>
  );
}

function SearchView() {
  const [query, setQuery] = useState("");
  const [reports, setReports] = useState<Report[]>([]);
  const [items, setItems] = useState<Passage[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggle = (r: Report) => setReports((rs) => (rs.includes(r) ? rs.filter((x) => x !== r) : [...rs, r]));

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (query.trim().length < 2) return;
    setLoading(true);
    setError(null);
    try {
      setItems((await search(query.trim(), reports)).passages);
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
    }
  }

  return (
    <section>
      <form onSubmit={submit} className="search">
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="e.g. SSP5-8.5 sea level rise 2100" />
        <button type="submit" disabled={loading}>{loading ? "…" : "Search"}</button>
      </form>
      <div className="filters">
        {REPORTS.map((r) => (
          <label key={r}>
            <input type="checkbox" checked={reports.includes(r)} onChange={() => toggle(r)} /> {r}
          </label>
        ))}
      </div>
      {error && <p className="error">{error}</p>}
      {items && <Passages items={items} />}
    </section>
  );
}

function Passages({ items }: { items: Passage[] }) {
  if (!items.length) return <p className="muted">No passages.</p>;
  return (
    <ol className="passages">
      {items.map((p) => (
        <li key={p.chunk_id}>
          <div className="meta">
            <span className={`badge ${p.report}`}>{p.report}</span>
            <span className="where">{p.context}</span>
            {p.page_printed && <span className="page">p. {p.page_printed}</span>}
            {p.score != null && <span className="score">{p.score.toFixed(3)}</span>}
          </div>
          {p.kind === "figure" && p.figure_id && (
            <a href={figureImage(p.figure_id)} target="_blank" rel="noreferrer">
              <img className="thumb" src={figureImage(p.figure_id)} alt={p.context ?? "figure"} loading="lazy" />
            </a>
          )}
          <details>
            <summary>{p.text.slice(0, 220)}{p.text.length > 220 ? "…" : ""}</summary>
            <p className="full">{p.text}</p>
          </details>
        </li>
      ))}
    </ol>
  );
}

/** Minimal Markdown: paragraphs, bullet lists, **bold**, *italic*. Citations [WGI, SPM A.1, p. 4] are highlighted. */
function renderAnswer(md: string): ReactNode[] {
  const blocks = md.split(/\n{2,}/);
  return blocks.map((block, i) => {
    const lines = block.split("\n");
    if (lines.every((l) => /^\s*[-*]\s+/.test(l))) {
      return <ul key={i}>{lines.map((l, j) => <li key={j}>{inline(l.replace(/^\s*[-*]\s+/, ""))}</li>)}</ul>;
    }
    const h = block.match(/^#{1,4}\s+(.*)/);
    if (h) return <h3 key={i}>{inline(h[1])}</h3>;
    return <p key={i}>{inline(block)}</p>;
  });
}

function inline(text: string): ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|\*[^*]+\*|\[(?:SYR|WGI{1,3})[^\]]*\])/g);
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) return <em key={i}>{part.slice(1, -1)}</em>;
    if (/^\[(SYR|WGI{1,3})/.test(part)) return <cite key={i}>{part}</cite>;
    return part;
  });
}
