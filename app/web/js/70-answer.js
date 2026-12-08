/* ---------- Zone 3: streamed answer ---------- */
function renderAnswer(card, text, incomplete = false) {
  card.textContent = "";
  for (const part of text.split(/(\[\d+\])/g)) {
    const m = /^\[(\d+)\]$/.exec(part);
    if (m) { const a = el("a", "cite", m[1]); a.href = `#source-${m[1]}`; a.onclick = (e) => { e.preventDefault(); jumpToSource(m[1]); }; card.append(a); }
    else card.append(part);
  }
  if (incomplete) card.append(" ", el("span", "incomplete", "[incomplete]"));
}
function jumpToSource(n) {
  const li = $(`source-${n}`); if (!li) return;
  li.scrollIntoView({ behavior: "smooth", block: "nearest" });
  li.classList.add("flash"); setTimeout(() => li.classList.remove("flash"), 1200);
}
function renderSources(sources) {
  const list = $("sources"); list.textContent = "";
  for (const s of sources) {
    const li = el("li", s.cited ? "cited" : ""); li.id = `source-${s.citation_index}`;
    li.append(el("b", "", `[${s.citation_index}] ${s.section.split(" > ").pop()} `), el("span", "muted", `· ${s.content_type} · score ${s.rerank_score}`), el("pre", "", s.snippet));
    list.append(li);
  }
}
function renderDone(r) {
  const card = $("answer-card"), t = r.telemetry, tm = t.timing_ms;
  card.className = r.grounded ? "" : "noanswer";
  renderAnswer(card, r.answer);
  renderSources(r.sources);
  const pill = $("confidence");
  pill.hidden = !r.sources.length;
  pill.className = "pill" + (t.confidence_band === "low" ? " low" : "");
  pill.textContent = t.confidence_band === "low" ? "Low confidence — verify sources" : `Confidence: ${t.top_confidence_pct}%`;
  const total = Object.values(t.tokens).reduce((a, b) => a + b, 0);
  $("t1").textContent = `${tm.total_ms}ms (Embed ${tm.embed_ms} · Search ${tm.retrieve_ms} · Rerank ${tm.rerank_ms} · LLM ${tm.llm_ms})`;
  $("t2").textContent = `Est. $${t.estimated_cost_usd.total.toFixed(5)} · ${total.toLocaleString()} tok · ${t.model_used ?? "no LLM call"}`;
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
  $("answer-wrap").hidden = false; $("confidence").hidden = true;
  $("sources").textContent = ""; $("t1").textContent = ""; $("t2").textContent = "";
  const card = $("answer-card"); card.className = "caret"; card.textContent = "";
  let text = "";
  try {
    const res = await fetch("/api/query", {
      method: "POST", signal: state.controller.signal,
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({ query: q }),
    });
    if (!res.ok) throw new Error(explain(res.status, await res.json().catch(() => ({}))));
    for await (const { event, data } of sseFrames(res)) {
      if (event === "sources") renderSources(data.sources);
      else if (event === "token") { text += data.delta; renderAnswer(card, text); card.classList.add("caret"); }
      else if (event === "done") renderDone(data);             // the audited answer replaces the streamed text
      else if (event === "error") throw new Error(data.error?.message ?? "Request failed");
    }
  } catch (e) {
    if (e.name === "AbortError") renderAnswer(card, text || "Stopped.", true);
    else { renderAnswer(card, text, !!text); if (!text) $("answer-wrap").hidden = true; showError(e.message); }
  } finally {
    card.classList.remove("caret"); state.controller = null; refresh();
  }
}

