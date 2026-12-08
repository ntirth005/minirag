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

async function api(url, body, method = body ? "POST" : "GET") {
  let init;
  if (body instanceof FormData) init = { method, body };
  else if (body) init = { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  else if (method !== "GET") init = { method };
  const res = await fetch(url, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(explain(res.status, data));
  return data;
}

function explain(status, data) {
  if (status === 429) return `${data.error?.message ?? "Too many requests."} Retry in ${data.error?.retry_after_sec ?? "a few"} s.`;
  return data.error?.message ?? "Request failed";
}

// pct = number (0-100) for a determinate bar, null for an indeterminate one.
function setProgress(label, pct = null) {
  const bar = $("bar");
  $("progress").hidden = false;
  $("progress-label").textContent = label;
  if (pct === null) bar.removeAttribute("value"); else bar.value = pct;
}
function clearProgress() { $("progress").hidden = true; }

async function guarded(fn) {
  setBusy(true); showError("");
  try { return await fn(); } catch (e) { showError(e.message); } finally { setBusy(false); clearProgress(); }
}

// fetch() cannot report upload progress, so files go through XMLHttpRequest.
function uploadWithProgress(url, form, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100)); };
    xhr.upload.onload = () => onProgress(100);
    xhr.onload = () => (xhr.status >= 200 && xhr.status < 300)
      ? resolve(xhr.response)
      : reject(new Error(explain(xhr.status, xhr.response ?? {})));
    xhr.onerror = () => reject(new Error("Network error while uploading"));
    xhr.send(form);
  });
}

async function ingest(source, text) {
  const r = await guarded(() => {
    setProgress("Indexing: chunking and embedding…");
    return api("/api/ingest", { source, text });
  });
  await indexed(r);
}

async function uploadFile(file) {
  const form = new FormData();
  form.append("file", file);
  const r = await guarded(async () => {
    setProgress(`Uploading ${file.name}… 0%`, 0);
    return uploadWithProgress("/api/ingest", form, (pct) =>
      pct < 100 ? setProgress(`Uploading ${file.name}… ${pct}%`, pct) : setProgress("Uploaded. Indexing: extracting, chunking and embedding…"));
  });
  await indexed(r);
}

async function indexed(r) {
  if (!r) return;
  $("status").textContent =
    `Indexed ${r.stats.chunk_count} chunks${r.stats.deduplicated ? " (already indexed)" : ""} in ${r.telemetry.total_ms} ms`;
  await loadDocs();
}

async function loadDocs() {
  let data;
  try { data = await api("/api/documents", null, "GET"); } catch { return; }
  const list = $("docs"); list.textContent = "";
  $("docs-section").hidden = data.documents.length === 0;
  for (const d of data.documents) {
    const li = document.createElement("li");
    const head = document.createElement("div"); head.className = "doc-head";
    const label = document.createElement("span");
    const b = d.block_breakdown;
    label.textContent = `${d.title} · ${d.chunk_count} chunks (${b.prose} prose, ${b.table} table, ${b.code} code)`;
    const actions = document.createElement("div");
    const view = document.createElement("button"); view.className = "link"; view.textContent = "Chunks";
    const del = document.createElement("button"); del.className = "link danger"; del.textContent = "Delete";
    actions.append(view, del); head.append(label, actions); li.append(head);
    const chunks = document.createElement("div"); chunks.hidden = true; li.append(chunks);
    view.onclick = async () => {
      if (!chunks.hidden) { chunks.hidden = true; return; }
      const c = await guarded(() => api(`/api/documents/${d.doc_id}/chunks`, null, "GET"));
      if (c) { renderChunks(chunks, c.chunks); chunks.hidden = false; }
    };
    del.onclick = async () => { await guarded(() => api(`/api/documents?doc_id=${d.doc_id}`, null, "DELETE")); await loadDocs(); };
    list.append(li);
  }
}

// Chunk rows are collapsed to one line; [Preview] reveals the raw chunk text (as text, never HTML).
function renderChunks(box, chunks) {
  box.textContent = "";
  for (const c of chunks) {
    const row = document.createElement("div"); row.className = "chunk";
    const left = document.createElement("span");
    left.textContent = `#${String(c.position + 1).padStart(2, "0")}  ${c.short_id}…  [${c.section.split(" > ").pop()}]`;
    const right = document.createElement("span"); right.className = "muted";
    right.textContent = `${c.token_count} tok · ${c.overlap_percent}% overlap · `;
    const btn = document.createElement("button"); btn.className = "link"; btn.textContent = "Preview";
    right.append(btn); row.append(left, right); box.append(row);
    const pre = document.createElement("pre"); pre.hidden = true; pre.textContent = c.display_text; box.append(pre);
    btn.onclick = () => { pre.hidden = !pre.hidden; };
  }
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
  const r = await guarded(() => {
    setProgress("Searching, reranking and writing a cited answer…");
    return api("/api/query", { query: queryEl.value.trim() });
  });
  if (r) renderResult(r);
}

$("file").onchange = (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) uploadFile(f); };

// Window-level drag-and-drop: the whole page is the drop target.
let dragDepth = 0;
window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; $("drop").hidden = false; });
window.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $("drop").hidden = true; });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => {
  e.preventDefault(); dragDepth = 0; $("drop").hidden = true;
  const f = e.dataTransfer?.files?.[0];
  if (f) uploadFile(f);
});

$("sample-btn").onclick = async () => {
  const s = await guarded(() => api("/api/sample"));
  if (!s) return;
  textEl.value = s.content; queryEl.value = s.suggested_queries[0]; refresh();
loadDocs();
  await ingest(s.source, s.content);
};
indexBtn.onclick = () => ingest("pasted-text", textEl.value);
askBtn.onclick = ask;
textEl.oninput = queryEl.oninput = refresh;
queryEl.onkeydown = (e) => { if (e.key === "Enter" && !askBtn.disabled) ask(); };
refresh();
loadDocs();
