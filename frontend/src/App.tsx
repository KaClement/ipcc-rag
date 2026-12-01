import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { apiUrl, ask, figureImage, search, REPORTS, type AskResponse, type Figure, type Passage, type Report } from "./api";
import { REPORT_INFO } from "./reports";

type Mode = "ask" | "search";

// 6 of 8 bring back figures (checked on the live site: each returns verified figures)
const EXAMPLES = [
  "Show me the figure of temperature increase over time.",
  "Show the figure of projected sea level rise to 2100 under different scenarios.",
  "Show the map of observed changes in hot extremes across world regions.",
  "Show the figure of global greenhouse gas emissions over time.",
  "Show the figure of how extreme heat events become more frequent with warming.",
  "Show the figure of climate risks increasing with each level of global warming.",
  "How much has the world warmed since pre-industrial times?",
  "What are the limits to adaptation for coastal communities?",
];

export default function App() {
  const [mode, setMode] = useState<Mode>("ask");
  const [searchFilter, setSearchFilter] = useState<Report[]>([]);

  const openSearch = (r?: Report) => {
    setSearchFilter(r ? [r] : []);
    setMode("search");
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  return (
    <>
      <div className="notice">
        <div className="wrap">
          Independent tool built on the published AR6 reports. Not affiliated with or endorsed by the IPCC.
        </div>
      </div>
      <header className="site-header">
        <div className="wrap header-row">
          <a className="brand" href="/" onClick={(e) => { e.preventDefault(); setMode("ask"); }}>
            <BrandMark />
            <span className="brand-text">
              <span className="brand-name">AR6 Explorer</span>
              <span className="brand-tag">Climate assessment reader</span>
            </span>
          </a>
          <nav className="main-nav" aria-label="Main">
            <button className={mode === "ask" ? "on" : ""} onClick={() => setMode("ask")}>Ask a question</button>
            <button className={mode === "search" ? "on" : ""} onClick={() => openSearch()}>Search passages</button>
            <a href="#reports">The reports</a>
          </nav>
        </div>
      </header>

      {mode === "ask" ? <AskView /> : <SearchView key={searchFilter.join(",")} initialReports={searchFilter} />}

      <ReportsSection onSearch={openSearch} />
      <Footer />
    </>
  );
}

/* ---------- Ask ---------- */

function AskView() {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<AskResponse | null>(null);
  const [asked, setAsked] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [highlight, setHighlight] = useState<string | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);

  // the question box grows with its text, so the whole question is always visible
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [question]);

  async function submit(e?: FormEvent, q = question) {
    e?.preventDefault();
    if (q.trim().length < 2 || loading) return;
    setLoading(true);
    setError(null);
    setResult(null);
    setAsked(q.trim());
    try {
      setResult(await ask(q.trim()));
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
    }
  }

  function jumpToSource(report: Report, page: string | null) {
    if (!result) return;
    const match =
      result.sources.find((s) => s.report === report && page && s.page_printed === page) ??
      result.sources.find((s) => s.report === report);
    if (!match) return;
    document.getElementById(`src-${match.chunk_id}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    setHighlight(match.chunk_id);
  }

  useEffect(() => {
    if (!highlight) return;
    const t = setTimeout(() => setHighlight(null), 1800);
    return () => clearTimeout(t);
  }, [highlight]);

  return (
    <>
      <Hero
        variant="ask"
        kicker="Intergovernmental Panel on Climate Change · Sixth Assessment Report"
        title="Ask the UN's climate science report"
        lede="Get short, plain-language answers from the latest global review of climate science (2021–2023), with a link to the source page for every claim."
      >
        <form onSubmit={submit} className="ask-form">
          <label htmlFor="q" className="sr-only">Your question</label>
          <textarea
            id="q"
            value={question}
            ref={box}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && !e.shiftKey && submit(e)}
            placeholder="Ask anything about climate change…"
            rows={1}
          />
          <button type="submit" disabled={loading || question.trim().length < 2} aria-label={loading ? "Researching" : "Ask"}>
            {loading ? <span className="spinner" /> : <SendIcon />}
          </button>
        </form>
      </Hero>

      <main className="wrap content">
        {!result && !loading && !error && (
          <section className="examples-block">
            <SectionHeading kicker="Get started" title="Example questions" />
            <div className="examples">
              {EXAMPLES.map((q) => (
                <button key={q} onClick={() => { setQuestion(q); submit(undefined, q); }}>
                  <span>{q}</span>
                  <Arrow />
                </button>
              ))}
            </div>
          </section>
        )}

        {loading && (
          <section className="loading">
            <p className="asked">{asked}</p>
            <LoadingSteps />
            <div className="skeleton" aria-hidden="true">
              <span /><span /><span /><span />
            </div>
          </section>
        )}

        {error && <p className="error" role="alert">{error}</p>}

        {result && (
          <div className="result-grid">
            <article className="answer">
              <span className="kicker">Answer</span>
              <h2 className="asked">{asked}</h2>
              {result.notices?.map((n) => <p key={n} className="notice-box">{n}</p>)}
              <div className={`answer-body ${result.blocked ? "blocked" : ""}`}>
                {result.blocked ? <p>{result.answer}</p> : renderAnswer(result.answer, jumpToSource)}
              </div>
              {result.figures?.length > 0 && <Figures items={result.figures} />}
              <p className="run-meta">
                {result.checks?.citations ? (
                  <>{result.checks.supported} of {result.checks.citations} citations matched to retrieved passages · </>
                ) : null}
                Based on {result.sources.length} passage{result.sources.length === 1 ? "" : "s"}
                {" · "}{result.tool_calls.length} search{result.tool_calls.length === 1 ? "" : "es"}
                {result.usage.turns ? ` · ${result.usage.turns} turns` : ""}
              </p>
            </article>
            {result.sources.length > 0 && (
              <aside className="sources">
                <h3 className="aside-title">{result.blocked ? "Passages consulted" : "Sources"}</h3>
                <Passages items={result.sources} highlight={highlight} compact />
              </aside>
            )}
          </div>
        )}
      </main>
    </>
  );
}

/* ---------- Search ---------- */

function SearchView({ initialReports }: { initialReports: Report[] }) {
  const [query, setQuery] = useState("");
  const [reports, setReports] = useState<Report[]>(initialReports);
  const [items, setItems] = useState<Passage[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => inputRef.current?.focus(), []);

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
    <>
      <Hero
        variant="ask"
        kicker="Sixth Assessment Report · AR6"
        title="Search the reports"
        lede="Find the original passages, figures and tables, ranked by relevance to your query."
      >
        <form onSubmit={submit} className="hero-form single">
          <label htmlFor="s" className="sr-only">Search query</label>
          <input
            id="s"
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="e.g. SSP5-8.5 sea level rise 2100"
          />
          <button type="submit" disabled={loading}>{loading ? "Searching…" : "Search"}</button>
        </form>
        <div className="filters" role="group" aria-label="Filter by report">
          <span className="filters-label">Reports</span>
          {REPORTS.map((r) => (
            <button
              key={r}
              type="button"
              className={`chip ${r} ${reports.includes(r) ? "on" : ""}`}
              aria-pressed={reports.includes(r)}
              onClick={() => toggle(r)}
            >
              {r}
            </button>
          ))}
          {reports.length > 0 && (
            <button type="button" className="chip-clear" onClick={() => setReports([])}>Clear</button>
          )}
        </div>
      </Hero>

      <main className="wrap content">
        {error && <p className="error" role="alert">{error}</p>}
        {loading && <div className="progress"><span /></div>}
        {items && !loading && (
          <section>
            <SectionHeading
              kicker="Results"
              title={`${items.length} passage${items.length === 1 ? "" : "s"}`}
              note={reports.length ? `in ${reports.join(", ")}` : "across all reports"}
            />
            <Passages items={items} />
          </section>
        )}
        {!items && !loading && !error && (
          <p className="muted empty">Enter a query above. Use the report chips to narrow the search.</p>
        )}
      </main>
    </>
  );
}

/* ---------- Shared pieces ---------- */

function Hero({ kicker, title, lede, children, variant }: { kicker: string; title: string; lede: string; children: ReactNode; variant?: "ask" }) {
  return (
    <section className={variant ? `hero hero-${variant}` : "hero"}>
      <div className="wrap hero-inner">
        <span className="hero-kicker">{kicker}</span>
        <h1>{title}</h1>
        <p className="hero-lede">{lede}</p>
        {children}
      </div>
      <div className="wg-band" aria-hidden="true">
        {REPORTS.map((r) => <span key={r} className={r} />)}
      </div>
    </section>
  );
}

function SectionHeading({ kicker, title, note }: { kicker: string; title: string; note?: string }) {
  return (
    <div className="section-heading">
      <span className="kicker">{kicker}</span>
      <h2>
        {title}
        {note && <span className="note"> {note}</span>}
      </h2>
    </div>
  );
}

/** Drop PDF control and private-use glyphs and the redundant "IPCC AR6 WGI >" prefix. */
const clean = (t: string) => t.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F\uE000-\uF8FF]/g, "").replace(/[ \t]{2,}/g, " ");
const cleanContext = (c: string) => clean(c).replace(/^IPCC AR6 (SYR|WGI{1,3})\s*>\s*/, "");

function Passages({ items, highlight, compact }: { items: Passage[]; highlight?: string | null; compact?: boolean }) {
  const [zoom, setZoom] = useState<Zoom | null>(null);
  if (!items.length) return <p className="muted">No passages found.</p>;
  return (
    <>
    {zoom && <Lightbox {...zoom} onClose={() => setZoom(null)} />}
    <ol className={`passages ${compact ? "compact" : ""}`}>
      {items.map((raw, i) => {
        const p = { ...raw, text: clean(raw.text) };
        return (
        <li key={p.chunk_id} id={`src-${p.chunk_id}`} className={`passage ${p.report} ${highlight === p.chunk_id ? "flash" : ""}`}>
          <div className="passage-head">
            <span className="num">{i + 1}</span>
            <span className={`report-tag ${p.report}`}>{p.report}</span>
            {p.kind !== "text" && <span className="kind">{p.kind}</span>}
            {p.page_printed && <span className="page">p. {p.page_printed}</span>}
            {p.score != null && !compact && <span className="score" title="Relevance score">{p.score.toFixed(3)}</span>}
          </div>
          {p.context && <p className="context">{cleanContext(p.context)}</p>}
          {p.kind === "figure" && p.figure_id && (
            <button type="button" className="thumb-link zoomable" title="Enlarge"
                    onClick={() => setZoom({ src: figureImage(p.figure_id!), alt: p.context ?? "Figure",
                                             caption: [p.report, p.page_printed && `p. ${p.page_printed}`].filter(Boolean).join(" · ") })}>
              <img className="thumb" src={figureImage(p.figure_id)} alt={p.context ?? "Figure"} loading="lazy" />
            </button>
          )}
          <details>
            <summary>{p.text.slice(0, compact ? 160 : 260)}{p.text.length > (compact ? 160 : 260) ? "…" : ""}</summary>
            <p className="full">{p.text}</p>
          </details>
        </li>
        );
      })}
    </ol>
    </>
  );
}

function Figures({ items }: { items: Figure[] }) {
  const [zoom, setZoom] = useState<Zoom | null>(null);
  return (
    <section className="figures">
      {zoom && <Lightbox {...zoom} onClose={() => setZoom(null)} />}
      {items.map((f) => {
        const caption = f.caption ? clean(f.caption) : "";
        return (
          <figure key={f.figure_id} className={`figure ${f.report ?? ""}`}>
            {f.images.map((src, i) => (
              <button key={i} type="button" className="zoomable" title="Enlarge"
                      onClick={() => setZoom({ src: apiUrl(src), alt: f.label ?? "Figure",
                                               caption: [f.report, f.label, f.page_printed && `p. ${f.page_printed}`].filter(Boolean).join(" · ") })}>
                <img src={apiUrl(src)} alt={f.label ?? "Figure"} loading="lazy" />
              </button>
            ))}
            <figcaption>
              <span className="figure-label">
                {f.report && <span className={`report-tag ${f.report}`}>{f.report}</span>}
                {f.label && <strong>{f.label}</strong>}
                {f.page_printed && <span className="page">p. {f.page_printed}</span>}
              </span>
              {caption && (
                <details>
                  <summary>{caption.slice(0, 180)}{caption.length > 180 ? "…" : ""}</summary>
                  <p>{caption}</p>
                </details>
              )}
            </figcaption>
          </figure>
        );
      })}
    </section>
  );
}

function ReportsSection({ onSearch }: { onSearch: (r: Report) => void }) {
  return (
    <section id="reports" className="reports-section">
      <div className="wrap">
        <SectionHeading kicker="Coverage" title="The four AR6 reports" />
        <div className="report-cards">
          {REPORTS.map((r) => {
            const info = REPORT_INFO[r];
            return (
              <article key={r} className={`report-card ${r}`}>
                <span className="card-label">{info.label}</span>
                <h3>{info.title}</h3>
                <p>{info.blurb}</p>
                <div className="card-foot">
                  <span className="year">{info.year}</span>
                  <button onClick={() => onSearch(r)}>Search this report <Arrow /></button>
                </div>
              </article>
            );
          })}
        </div>
      </div>
    </section>
  );
}

function Footer() {
  return (
    <footer className="site-footer">
      <div className="wrap footer-grid">
        <div>
          <div className="footer-brand"><BrandMark light /> AR6 Explorer</div>
          <p>
            A retrieval-augmented reader for the IPCC Sixth Assessment Report. Answers are generated automatically and
            may contain errors: always check the cited passages.
          </p>
        </div>
        <div>
          <h4>Reports covered</h4>
          <ul>
            {REPORTS.map((r) => <li key={r}>{REPORT_INFO[r].label}: {REPORT_INFO[r].title}</li>)}
          </ul>
        </div>
        <div>
          <h4>Disclaimer</h4>
          <p>
            This is an independent project. It is not affiliated with, endorsed by or produced by the Intergovernmental
            Panel on Climate Change. Report content remains the work of its authors.
          </p>
        </div>
      </div>
    </footer>
  );
}

function BrandMark({ light }: { light?: boolean }) {
  return (
    <svg className="brand-mark" viewBox="0 0 40 40" aria-hidden="true">
      <circle cx="20" cy="20" r="18" fill="none" stroke={light ? "#fff" : "var(--primary)"} strokeWidth="2.5" />
      <path d="M6 24c5-3 9-3 14 0s9 3 14 0" fill="none" stroke="var(--wgi)" strokeWidth="2.5" strokeLinecap="round" />
      <path d="M6 18c5-3 9-3 14 0s9 3 14 0" fill="none" stroke="var(--wgii)" strokeWidth="2.5" strokeLinecap="round" />
      <path d="M8 12c4-2.5 8-2.5 12 0s8 2.5 12 0" fill="none" stroke="var(--wgiii)" strokeWidth="2.5" strokeLinecap="round" />
    </svg>
  );
}

function SendIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 19V5M5 12l7-7 7 7" />
    </svg>
  );
}

/* ---------- Loading + image zoom ---------- */

const STEPS = ["Searching the reports", "Reading the most relevant passages", "Checking every citation"];

function LoadingSteps() {
  const [step, setStep] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setStep((s) => Math.min(s + 1, STEPS.length - 1)), 4000);
    return () => clearInterval(t);
  }, []);
  return (
    <ol className="steps" aria-live="polite">
      {STEPS.map((label, i) => (
        <li key={label} className={i < step ? "done" : i === step ? "active" : ""}>
          <span className="dot" aria-hidden="true" />
          {label}
        </li>
      ))}
    </ol>
  );
}

type Zoom = { src: string; alt: string; caption?: string };

/** Full-window view of a figure: Escape, the close button or a click outside the image closes it;
 *  a click on the image switches between "fit to window" and full size. */
function Lightbox({ src, alt, caption, onClose }: Zoom & { onClose: () => void }) {
  const [full, setFull] = useState(false);
  const close = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    close.current?.focus();
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
    };
  }, [onClose]);
  return (
    <div className="lightbox" role="dialog" aria-modal="true" aria-label={alt} onClick={onClose}>
      <button ref={close} type="button" className="lightbox-close" aria-label="Close" onClick={onClose}>
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
          <path d="M6 6l12 12M18 6L6 18" />
        </svg>
      </button>
      <div className={`lightbox-stage ${full ? "full" : ""}`} onClick={(e) => e.stopPropagation()}>
        <img src={src} alt={alt} onClick={() => setFull((f) => !f)} title={full ? "Fit to window" : "Full size"} />
      </div>
      {caption && <p className="lightbox-caption" onClick={(e) => e.stopPropagation()}>{caption}</p>}
    </div>
  );
}

function Arrow() {
  return (
    <svg className="arrow" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M3 8h9M8.5 4l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/* ---------- Answer rendering ---------- */

type Jump = (report: Report, page: string | null) => void;

/** Minimal Markdown: paragraphs, bullet lists, headings, **bold**, *italic*. Citations like [WGI, SPM A.1, p. 4] become chips. */
function renderAnswer(md: string, jump: Jump): ReactNode[] {
  const out: ReactNode[] = [];
  md = md.replace(/!\[[^\]]*\]\([^)]*\)/g, "");      // markdown images: figures are shown below the answer
  md.split(/\n{2,}/).forEach((block, i) => {
    const h = block.match(/^#{1,4}\s+(.*)/);
    if (h) {
      out.push(<h3 key={i}>{inline(h[1], jump)}</h3>);
      return;
    }
    // Group consecutive bullet lines into a list; other lines become paragraphs.
    let bullets: string[] = [];
    let para: string[] = [];
    const flush = (k: string) => {
      if (para.length) out.push(<p key={`${k}p`}>{inline(para.join(" "), jump)}</p>);
      if (bullets.length) out.push(<ul key={`${k}u`}>{bullets.map((b, j) => <li key={j}>{inline(b, jump)}</li>)}</ul>);
      para = [];
      bullets = [];
    };
    block.split("\n").forEach((line, j) => {
      const b = line.match(/^\s*[-*]\s+(.*)/);
      if (b) {
        if (para.length) flush(`${i}-${j}`);
        bullets.push(b[1]);
      } else if (line.trim()) {
        if (bullets.length) flush(`${i}-${j}`);
        para.push(line.trim());
      }
    });
    flush(`${i}-end`);
  });
  return out;
}

function inline(text: string, jump: Jump): ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|\*[^*]+\*|\[(?:SYR|WGI{1,3})[^\]]*\])/g);
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) return <em key={i}>{part.slice(1, -1)}</em>;
    const c = part.match(/^\[(SYR|WGIII|WGII|WGI)\b(.*)\]$/);
    if (c) {
      const report = c[1] as Report;
      const page = c[2].match(/p\.\s*([\w.-]+)/)?.[1] ?? null;
      return (
        <button key={i} type="button" className={`cite ${report}`} onClick={() => jump(report, page)} title="Show source">
          {part.slice(1, -1)}
        </button>
      );
    }
    return part;
  });
}
