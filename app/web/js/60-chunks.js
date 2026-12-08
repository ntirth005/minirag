/* ---------- Zone 2: chunk inspector (fetched on demand, rows collapsed) ---------- */
async function loadChunks() {
  const box = $("chunks"); box.textContent = "";
  const doc = state.docs.find((d) => d.doc_id === state.active);
  if (!doc) { $("chunk-summary").textContent = "Select a document to inspect its chunks."; return; }
  $("chunk-summary").textContent = "Loading chunks…";
  let data;
  try { data = await api(`/api/documents/${doc.doc_id}/chunks`); } catch (e) { $("chunk-summary").textContent = e.message; return; }
  // Overlap is only applied inside a section that had to be split, so report what actually happened.
  const overlapped = data.chunks.filter((c) => c.overlap_tokens > 0).length;
  $("chunk-summary").textContent = `${data.chunks.length} chunks · 900 tok target · ` +
    (overlapped ? `${overlapped} overlapped (target 12%, in split sections)` : "no overlap needed (no section exceeded the target)");
  for (const c of data.chunks) {
    const row = el("div", "chunk"), line = el("div", "line");
    const label = el("span", "l mono", `#${String(c.position + 1).padStart(2, "0")}  ${c.short_id}…  [${c.section.split(" > ").pop()}]`);
    const right = el("span", "r", `${c.token_count} tok · ${c.overlap_percent}% ovlp`);
    const btn = el("button", "btn ghost", "Preview");
    line.append(el("span", `type ${c.content_type}`, c.content_type), label, right, btn); row.append(line);
    const detail = el("div", "detail"); detail.hidden = true;
    const head = el("div", "row"), seg = el("span", "seg"), body = el("div");
    head.append(seg); detail.append(head, body); row.append(detail);
    let ready = false;
    btn.onclick = () => {
      detail.hidden = !detail.hidden;
      if (!detail.hidden && !ready) { modeView(body, seg, c.display_text); ready = true; }
    };
    row.id = `chunk-${c.position}`;
    box.append(row);
  }
}

