export type Report = "SYR" | "WGI" | "WGII" | "WGIII";
export const REPORTS: Report[] = ["SYR", "WGI", "WGII", "WGIII"];

export interface Passage {
  chunk_id: string;
  report: Report;
  kind: "text" | "figure" | "table";
  context: string | null;
  page_printed: string | null;
  text: string;
  score: number | null;
  section_id: string | null;
  figure_id: string | null;
  table_id: string | null;
}

export interface AskResponse {
  answer: string;
  sources: Passage[];
  tool_calls: { tool: string; args: Record<string, unknown> }[];
  usage: Record<string, number>;
  cache: "exact" | "semantic" | null;
  cached_question: string | null;
  similarity: number | null;
}

const BASE = import.meta.env.VITE_API_URL ?? "";

async function post<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}: ${await r.text()}`);
  return r.json() as Promise<T>;
}

export const ask = (question: string, noCache = false) =>
  post<AskResponse>("/api/ask", { question, no_cache: noCache });

export const search = (query: string, reports: Report[], k = 10) =>
  post<{ passages: Passage[] }>("/api/search", { query, reports: reports.length ? reports : null, k });

export const figureImage = (figureId: string, i = 0) => `${BASE}/api/figures/${figureId}/image/${i}`;
