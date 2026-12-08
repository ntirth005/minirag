const $ = (id) => document.getElementById(id);
const textEl = $("text"), queryEl = $("query"), indexBtn = $("index-btn"), askBtn = $("ask-btn");
let busy = false;

function setBusy(v) { busy = v; refresh(); askBtn.textContent = v ? "Working…" : "Ask"; }
function refresh() {
  indexBtn.disabled = busy || textEl.value.trim().length < 20;
  askBtn.disabled = busy || queryEl.value.trim().length < 3;
  $("sample-btn").disabled = busy;
}
function showError(msg) { $("error").textContent = msg; $("error").hidden = !msg; }

async function api(url, body) {
  const res = await fetch(url, body
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
    : undefined);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error?.message ?? "Request failed");
  return data;
}

async function guarded(fn) {
  setBusy(true); showError("");
  try { return await fn(); } catch (e) { showError(e.message); } finally { setBusy(false); }
}

async function ingest(source, text) {
  const r = await guarded(() => api("/api/ingest", { source, text }));
  if (r) $("status").textContent =
    `Indexed ${r.stats.chunk_count} chunks${r.stats.deduplicated ? " (already indexed)" : ""} in ${r.telemetry.total_ms} ms`;
}

// Answer text is inserted as text nodes only; [n] markers become links. No HTML is ever injected.
function renderAnswer(text) {
  const box = $("answer"); box.textContent = "";
  for (const part of text.split(/(\[\d+\])/g)) {
    const m = /^\[(\d+)\]$/.exec(part);
    if (m) {
      const a = document.createElement("a");
      a.className = "cite"; a.href = `#source-${m[1]}`; a.textContent = m[1];
      box.append(a);
    } else box.append(part);
  }
}

function renderResult(r) {
  const t = r.telemetry;
  renderAnswer(r.answer);
  $("warn").hidden = t.confidence_band !== "low";
  $("telemetry").textContent =
    `Confidence: ${t.top_confidence_pct}% · ${t.timing_ms.total_ms} ms (embed ${t.timing_ms.embed_ms} · retrieve ${t.timing_ms.retrieve_ms}` +
    ` · rerank ${t.timing_ms.rerank_ms} · llm ${t.timing_ms.llm_ms}) · ~$${t.estimated_cost_usd.total.toFixed(6)} · ${t.model_used ?? "no LLM call"}`;
  const list = $("sources"); list.textContent = "";
  for (const s of r.sources) {
    const li = document.createElement("li");
    li.id = `source-${s.citation_index}`; li.className = s.cited ? "cited" : "";
    const head = document.createElement("b");
    head.textContent = `[${s.citation_index}] ${s.title} `;
    const meta = document.createElement("span");
    meta.className = "muted"; meta.textContent = `· ${s.section} · ${s.content_type} · score ${s.rerank_score}`;
    const pre = document.createElement("pre"); pre.textContent = s.snippet;
    li.append(head, meta, pre); list.append(li);
  }
  $("result").hidden = false;
}

async function ask() {
  $("result").hidden = true;
  const r = await guarded(() => api("/api/query", { query: queryEl.value.trim() }));
  if (r) renderResult(r);
}

$("sample-btn").onclick = async () => {
  const s = await guarded(() => api("/api/sample"));
  if (!s) return;
  textEl.value = s.content; queryEl.value = s.suggested_queries[0]; refresh();
  await ingest(s.source, s.content);
};
indexBtn.onclick = () => ingest("pasted-text", textEl.value);
askBtn.onclick = ask;
textEl.oninput = queryEl.oninput = refresh;
queryEl.onkeydown = (e) => { if (e.key === "Enter" && !askBtn.disabled) ask(); };
refresh();
