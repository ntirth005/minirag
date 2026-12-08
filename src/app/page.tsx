"use client";

import { useState } from "react";
import type { QueryResponse } from "@/services/pipeline-types";

interface ApiError {
  error: { message: string };
}

async function post<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok) throw new Error((data as ApiError).error?.message ?? "Request failed");
  return data as T;
}

function AnswerText({ text }: { text: string }) {
  // Render [n] markers as pills; everything else stays plain text (no HTML injection).
  return (
    <p className="whitespace-pre-wrap leading-relaxed">
      {text.split(/(\[\d+\])/g).map((part, i) =>
        /^\[\d+\]$/.test(part) ? (
          <a key={i} href={`#source-${part.slice(1, -1)}`} className="mx-0.5 rounded bg-indigo-100 px-1 text-xs font-semibold text-indigo-700">
            {part.slice(1, -1)}
          </a>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </p>
  );
}

export default function Home() {
  const [text, setText] = useState("");
  const [status, setStatus] = useState("");
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<QueryResponse | null>(null);
  const [error, setError] = useState("");

  async function run<T>(fn: () => Promise<T>): Promise<T | undefined> {
    setBusy(true);
    setError("");
    try {
      return await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  async function ingest(source: string, content: string) {
    const r = await run(() => post<{ stats: { chunk_count: number; deduplicated: boolean }; telemetry: { total_ms: number } }>("/api/ingest", { source, text: content }));
    if (r) setStatus(`Indexed ${r.stats.chunk_count} chunks${r.stats.deduplicated ? " (already indexed)" : ""} in ${r.telemetry.total_ms} ms`);
  }

  async function loadSample() {
    const s = await run(async () => (await fetch("/api/sample")).json() as Promise<{ source: string; content: string; suggested_queries: string[] }>);
    if (!s) return;
    setText(s.content);
    setQuery(s.suggested_queries[0]);
    await ingest(s.source, s.content);
  }

  async function ask() {
    setResult(null);
    const r = await run(() => post<QueryResponse>("/api/query", { query }));
    if (r) setResult(r);
  }

  const t = result?.telemetry;
  return (
    <main className="mx-auto max-w-3xl space-y-6 p-6">
      <header>
        <h1 className="text-2xl font-semibold">Minirag</h1>
        <p className="text-sm text-slate-500">Session data auto-deletes after 1 hour.</p>
      </header>

      <section className="space-y-2">
        <textarea className="h-40 w-full rounded border p-2 text-sm" placeholder="Paste text or Markdown…" value={text} onChange={(e) => setText(e.target.value)} />
        <div className="flex items-center gap-3">
          <button className="rounded bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50" disabled={busy || text.trim().length < 20} onClick={() => ingest("pasted-text", text)}>
            Index
          </button>
          <button className="rounded border px-3 py-1.5 text-sm disabled:opacity-50" disabled={busy} onClick={loadSample}>
            Load sample
          </button>
          <span className="text-sm text-slate-500">{status}</span>
        </div>
      </section>

      <section className="flex gap-2">
        <input className="flex-1 rounded border p-2 text-sm" placeholder="Ask a question about your documents…" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Enter" && query.trim().length >= 3 && !busy && ask()} />
        <button className="rounded bg-indigo-600 px-4 py-2 text-sm text-white disabled:opacity-50" disabled={busy || query.trim().length < 3} onClick={ask}>
          {busy ? "Working…" : "Ask"}
        </button>
      </section>

      {error && <p className="rounded bg-red-50 p-3 text-sm text-red-700">{error}</p>}

      {result && t && (
        <section className="space-y-4">
          <div className="rounded border p-4">
            <AnswerText text={result.answer} />
            {t.confidence_band === "low" && <p className="mt-2 text-xs text-amber-700">Low confidence — please verify against the sources.</p>}
          </div>
          <p className="text-xs text-slate-500">
            Confidence: {t.top_confidence_pct}% · {t.timing_ms.total_ms} ms (embed {t.timing_ms.embed_ms} · retrieve {t.timing_ms.retrieve_ms} · rerank {t.timing_ms.rerank_ms} · llm {t.timing_ms.llm_ms}) · ~$
            {t.estimated_cost_usd.total.toFixed(6)} · {t.model_used ?? "no LLM call"}
          </p>
          <ol className="space-y-2">
            {result.sources.map((s) => (
              <li key={s.chunk_id} id={`source-${s.citation_index}`} className={`rounded border p-3 text-sm ${s.cited ? "border-indigo-300" : ""}`}>
                <div className="font-medium">
                  [{s.citation_index}] {s.title} <span className="font-normal text-slate-500">· {s.section} · {s.content_type} · score {s.rerank_score}</span>
                </div>
                <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap text-xs text-slate-600">{s.snippet}</pre>
              </li>
            ))}
          </ol>
        </section>
      )}
    </main>
  );
}
