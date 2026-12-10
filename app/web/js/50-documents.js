/* ---------- Zone 1: intake, sample, documents ---------- */
async function indexed(r, text) {
  if (!r) return;
  if (text) state.texts[r.doc_id] = { title: r.title, text };
  $("status").textContent = `Indexed ${r.stats.chunk_count} chunks${r.stats.deduplicated ? " (already indexed)" : ""} in ${r.telemetry.total_ms} ms`;
  state.active = r.doc_id;
  await loadDocs();
  switchZone("z2", true);
}
async function ingest(source, text) {
  const r = await guarded(() => { setProgress("Indexing: chunking and embedding…"); return api("/api/ingest", { source, text }); });
  await indexed(r, text);
}
async function uploadFile(file) {
  const form = new FormData(); form.append("file", file);
  const readable = /\.(md|txt)$/i.test(file.name) ? file.text() : Promise.resolve(null);
  const r = await guarded(async () => {
    setProgress(`Uploading ${file.name}… 0%`, 0);
    return uploadWithProgress("/api/ingest", form, (pct) =>
      pct < 100 ? setProgress(`Uploading ${file.name}… ${pct}%`, pct) : setProgress("Uploaded. Indexing: extracting, chunking and embedding…"));
  });
  await indexed(r, await readable);
}
async function loadSample() {
  if (!state.sample) state.sample = await api("/api/sample");
  return state.sample;
}
async function loadDocs() {
  let data;
  try { data = await api("/api/documents"); } catch { data = { documents: [] }; }
  $("docs-loading").hidden = true;
  state.docs = data.documents;
  const max = data.max_documents ?? 5;
  $("docs-count").textContent = `${state.docs.length}/${max} documents`;
  $("docs-count").classList.toggle("full", state.docs.length >= max);
  if (!state.docs.some((d) => d.doc_id === state.active)) state.active = state.docs[0]?.doc_id ?? null;
  const list = $("docs"); list.textContent = "";
  for (const d of state.docs) {
    const b = d.block_breakdown;
    const li = el("li", d.doc_id === state.active ? "active" : "");
    li.append(el("span", "t", d.title), el("span", "m", `${d.chunk_count} chunks · ${b.prose}p ${b.table}t ${b.code}c`));
    if (state.texts[d.doc_id]) {
      const pv = el("button", "btn ghost", "Preview");
      pv.onclick = (e) => { e.stopPropagation(); openDocPreview(state.texts[d.doc_id].title, state.texts[d.doc_id].text); };
      li.append(pv);
    }
    const del = el("button", "btn ghost danger", "×"); del.title = "Delete document";
    del.onclick = async (e) => { e.stopPropagation(); await guarded(() => api(`/api/documents?doc_id=${d.doc_id}`, null, "DELETE")); delete state.texts[d.doc_id]; await loadDocs(); };
    li.append(del);
    li.onclick = () => { state.active = d.doc_id; loadDocs(); switchZone("z2", true); };
    list.append(li);
  }
  await loadChunks();
  refresh();
}
function openDocPreview(title, text) {
  $("doc-preview").hidden = false; $("doc-preview-title").textContent = title;
  modeView($("doc-preview-body"), $("doc-mode"), text);
}

