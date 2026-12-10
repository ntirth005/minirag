/* ---------- Zone 3: streamed answer ---------- */
const scoreText = (s) => [s.rerank_score !== null && `rerank ${s.rerank_score}`, s.cosine_score !== null && `cosine ${s.cosine_score}`].filter(Boolean).join(" · ") || "no score";
const fmtMs = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)} s` : `${n} ms`);
const chunkNo = (pos) => `#${String(pos + 1).padStart(2, "0")}`;
function renderAnswer(card, text, incomplete = false) {
  card.textContent = "";
  // One block per line: "- " lines become bullets, **bold** and `code` go through the safe inline() renderer.
  const lines = text.split("\n").filter((l) => l.trim());
  lines.forEach((line, i) => {
    const bullet = /^\s*[-*]\s+/.exec(line);
    const row = el("div", bullet ? "li" : "");
    for (const part of (bullet ? line.slice(bullet[0].length) : line).split(/(\[\d+\])/g)) {
      const m = /^\[(\d+)\]$/.exec(part);
      const src = m && state.sources[m[1]];
      if (src) {
        // The badge carries the chunk inspector's own number, so the answer points at a chunk instead of repeating it.
        const a = el("a", "cite", chunkNo(src.position)); a.href = "#"; a.title = `${sectionLabel(src.section)} · ${scoreText(src)}`;
        a.onclick = (e) => { e.preventDefault(); jumpToChunk(src); };
        row.append(a);
      } else inline(row, part);
    }
    if (incomplete && i === lines.length - 1) row.append(" ", el("span", "incomplete", "[incomplete]"));
    card.append(row);
  });
  if (incomplete && !lines.length) card.append(el("span", "incomplete", "[incomplete]"));
}
async function jumpToChunk(src) {
  if (state.active !== src.doc_id) { state.active = src.doc_id; await loadDocs(); }
  switchZone("z2", true);
  const row = $(`chunk-${src.position}`); if (!row) return;
  if (row.querySelector(".detail").hidden) row.querySelector("button").click();
  row.scrollIntoView({ behavior: "smooth", block: "nearest" });
  row.classList.add("flash"); setTimeout(() => row.classList.remove("flash"), 1500);
}
function setSources(sources) { state.sources = Object.fromEntries(sources.map((s) => [s.citation_index, s])); }
function renderDone(r) {
  const card = $("answer-card"), t = r.telemetry, tm = t.timing_ms;
  card.className = r.grounded ? "" : "noanswer";
  setSources(r.sources);
  if (r.usage) setUsage(r.usage);
  renderAnswer(card, r.answer);
  const pill = $("confidence");
  pill.hidden = !r.sources.length;
  pill.className = "pill" + (t.confidence_band === "low" ? " low" : "");
  pill.textContent = !t.reranker_enabled ? `Reranker off — top cosine ${t.top_cosine ?? "n/a"}` : t.confidence_band === "low" ? "Low confidence — verify sources" : `Confidence: ${t.top_confidence_pct}%`;
  const total = Object.values(t.tokens).reduce((a, b) => a + b, 0);
  const rerank = t.reranker_enabled ? `rerank ${fmtMs(tm.rerank_ms)}` : "rerank off";
  const llm = t.model_used ? `answer ${fmtMs(tm.llm_ms)}` : "no LLM call";
  $("t1").textContent = `${fmtMs(tm.total_ms)} total · embed ${fmtMs(tm.embed_ms)} · search ${fmtMs(tm.retrieve_ms)} · ${rerank} · ${llm}`;
  $("t1").title = "Where the time went: embedding the question, hybrid search in Qdrant, the Jina reranker, then the LLM writing the answer.";
  $("t2").textContent = `~$${t.estimated_cost_usd.total.toFixed(5)} · ${total.toLocaleString()} tokens (embedding + rerank + LLM) · ${t.model_used ?? "no LLM"}`;
}

// Minimal SSE reader: yields {event, data} for each frame.
async function* sseFrames(res) {
  const reader = res.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, i); buf = buf.slice(i + 2);
      const ev = /^event: (.*)$/m.exec(frame), data = /^data: (.*)$/m.exec(frame);
      if (ev && data) yield { event: ev[1], data: JSON.parse(data[1]) };
    }
  }
}

async function ask(question) {
  if (state.controller) { state.controller.abort(); return; }           // the Ask button doubles as Stop
  const q = (question ?? $("query").value).trim();
  if (q.length < 3) return;
  $("query").value = q;
  state.controller = new AbortController(); showError(""); refresh();
  $("answer-wrap").hidden = false; $("confidence").hidden = true; $("answer-q").textContent = q;
  state.sources = {}; $("t1").textContent = ""; $("t2").textContent = "";
  const card = $("answer-card"); card.className = "caret"; card.textContent = "";
  let text = "";
  try {
    const res = await fetch("/api/query", {
      method: "POST", signal: state.controller.signal,
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({ query: q, rerank: $("rerank").checked }),
    });
    if (!res.ok) throw new Error(explain(res.status, await res.json().catch(() => ({}))));
    for await (const { event, data } of sseFrames(res)) {
      if (event === "sources") setSources(data.sources);
      else if (event === "token") { text += data.delta; renderAnswer(card, text); card.classList.add("caret"); }
      else if (event === "done") renderDone(data);             // the audited answer replaces the streamed text
      else if (event === "error") {
        if (data.error?.code === "ERR_LLM_QUOTA") setUsage(data.error.details);
        throw new Error(data.error?.message ?? "Request failed");
      }
    }
  } catch (e) {
    if (e.name === "AbortError") renderAnswer(card, text || "Stopped.", true);
    else { renderAnswer(card, text, !!text); if (!text) $("answer-wrap").hidden = true; showError(e.message); }
  } finally {
    card.classList.remove("caret"); state.controller = null; refresh();
  }
}

