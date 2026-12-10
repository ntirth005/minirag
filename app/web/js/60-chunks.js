/* ---------- Zone 2: chunk inspector (fetched on demand, rows collapsed) ---------- */
const sectionLabel = (s) => { const all = s.split(" | "); return all[0].split(" > ").pop() + (all.length > 1 ? ` +${all.length - 1}` : ""); };
const chunkLabel = (c) => (c ? `#${String(c.position + 1).padStart(2, "0")}` : "neighbour");
async function loadChunks() {
  const box = $("chunks"); box.textContent = "";
  const doc = state.docs.find((d) => d.doc_id === state.active);
  if (!doc) { $("chunk-summary").textContent = "Select a document to inspect its chunks."; return; }
  $("chunk-summary").textContent = "Loading chunks…";
  let data;
  try { data = await api(`/api/documents/${doc.doc_id}/chunks`); } catch (e) { $("chunk-summary").textContent = e.message; return; }
  // Overlap is only applied inside a section that had to be split, so report what actually happened.
  const overlapped = data.chunks.filter((c) => c.overlap_tokens > 0).length;
  const merged = data.chunks.filter((c) => c.content_type === "mixed").length;
  const pcts = data.chunks.filter((c) => c.overlap_tokens > 0).map((c) => c.overlap_percent);
  const range = pcts.length ? `${Math.min(...pcts)}–${Math.max(...pcts)}%` : "";
  $("chunk-summary").textContent = `${data.chunks.length} chunks · 900 tok target · ` +
    (merged ? `${merged} merged from small neighbouring blocks or sections · ` : "") +
    (overlapped
      ? `${overlapped} with overlap (${range} of the chunk; whole sentences or lines copied from a neighbour, at most ~6% per side) · dotted text = that copied overlap, part of this chunk`
      : "no overlap in this document");
  for (const c of data.chunks) {
    const row = el("div", "chunk"), line = el("div", "line");
    const label = el("span", "l mono", `#${String(c.position + 1).padStart(2, "0")}  ${c.short_id}…  [${sectionLabel(c.section)}]`);
    const sides = `${c.overlap_before ? "↑" : "–"}${c.overlap_after ? "↓" : "–"}`;
    const right = el("span", "r", `${c.token_count} tok · ${c.overlap_percent}% ovlp ${sides}`);
    right.title = "Overlap: share of this chunk copied from its neighbours. ↑ = from the end of the previous chunk, ↓ = from the start of the next, – = none on that side.";
    const btn = el("button", "btn ghost", "Preview");
    const kinds = c.content_type === "mixed" ? [...new Set(c.block_types)].join("+") : c.content_type;
    line.append(el("span", `type ${c.content_type}`, kinds), label, right, btn); row.append(line);
    const detail = el("div", "detail"); detail.hidden = true;
    const head = el("div", "row"), seg = el("span", "seg"), body = el("div");
    // The overlap is real chunk text (embedded, reranked, sent to the LLM); it is only drawn dotted here.
    const side = (text, label) => { const d = el("div", "ctx"); d.append(el("div", "ctxlabel", label), el("div", "", text)); return d; };
    const prev = data.chunks[c.position - 1], next = data.chunks[c.position + 1];
    head.append(seg); detail.append(head);
    if (c.overlap_before) detail.append(side(c.overlap_before, `overlap · end of ${chunkLabel(prev)}`));
    detail.append(body);
    if (c.overlap_after) detail.append(side(c.overlap_after, `overlap · start of ${chunkLabel(next)}`));
    row.append(detail);
    let ready = false;
    btn.onclick = () => {
      detail.hidden = !detail.hidden;
      if (!detail.hidden && !ready) { modeView(body, seg, c.core_text); ready = true; }
    };
    row.id = `chunk-${c.position}`;
    box.append(row);
  }
}

