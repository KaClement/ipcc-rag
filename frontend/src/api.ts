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

export interface Figure {
  figure_id: string;
  report: Report | null;
  label: string | null;
  caption: string | null;
  page_printed: string | null;
  images: string[];
}

export interface AskResponse {
  answer: string;
  sources: Passage[];
  figures: Figure[];
  verified: boolean | null;
  checks: { citations?: number; supported?: number; unsupported?: string[] };
  notices: string[];
  blocked: "off_topic" | "unverified" | null;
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
  if (r.status === 429) throw new Error("Too many requests from your connection. Please wait a minute and try again.");
  if (r.status === 413) throw new Error("This question is too long.");
  if (r.status === 503) throw new Error("The service is busy right now. Please try again in a minute.");
  if (!r.ok) throw new Error(`The service could not answer (error ${r.status}). Please try again later.`);
  return r.json() as Promise<T>;
}

export const ask = (question: string) => post<AskResponse>("/api/ask", { question });

export const search = (query: string, reports: Report[], k = 10) =>
  post<{ passages: Passage[] }>("/api/search", { query, reports: reports.length ? reports : null, k });

/** Absolute URL for a path returned by the API (e.g. Figure.images). */
export const apiUrl = (path: string) => `${BASE}${path}`;

export const figureImage = (figureId: string, i = 0) => `${BASE}/api/figures/${figureId}/image/${i}`;
