/* ---------- layout, events, window-level drag and drop ---------- */
function switchZone(z, onlyMobile) {
  if (onlyMobile && getComputedStyle(document.querySelector("nav")).display === "none") return;
  for (const id of ["z1", "z2", "z3"]) $(id).classList.toggle("on", id === z);
  for (const b of document.querySelectorAll("nav button")) b.setAttribute("aria-selected", String(b.dataset.zone === z));
}
for (const b of document.querySelectorAll("nav button")) b.onclick = () => switchZone(b.dataset.zone);

let dragDepth = 0;
window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; $("drop").hidden = false; });
window.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $("drop").hidden = true; });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => { e.preventDefault(); dragDepth = 0; $("drop").hidden = true; const f = e.dataTransfer?.files?.[0]; if (f) uploadFile(f); });

$("browse-btn").onclick = () => $("file").click();
$("file").onchange = (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) uploadFile(f); };
$("index-btn").onclick = () => ingest("pasted-text", $("text").value);
$("sample-preview").onclick = async () => { const s = await guarded(loadSample); if (s) openDocPreview(s.title, s.content); };
$("sample-index").onclick = async () => { const s = await guarded(loadSample); if (s) await ingest(s.source, s.content); };
$("doc-preview-close").onclick = () => { $("doc-preview").hidden = true; };
$("clear-btn").onclick = async () => {
  await guarded(() => api("/api/documents", null, "DELETE"));
  state.texts = {}; state.active = null; $("answer-wrap").hidden = true; $("status").textContent = ""; $("doc-preview").hidden = true;
  await loadDocs();
};
$("ask-btn").onclick = () => ask();
$("query").onkeydown = (e) => { if (e.key === "Enter") ask(); };
$("text").oninput = $("query").oninput = refresh;

(async function hydrate() {
  refresh();
  loadSession().catch(() => {});
  loadDocs();
  try {
    const s = await loadSample();
    $("sample-name").textContent = s.source;
    for (const q of s.suggested_queries) {
      const chip = el("button", "chip", q); chip.title = q; chip.onclick = () => ask(q); $("chips").append(chip);
    }
    refresh();
  } catch { $("sample-name").textContent = "sample unavailable"; }
})();
