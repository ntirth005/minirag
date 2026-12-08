/* ---------- Mermaid (Visual mode): loaded lazily from a pinned version, rendered in strict mode ---------- */
const MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@12.4.1/dist/mermaid.esm.min.mjs";
let mermaidReady = null, mermaidSeq = 0;
function loadMermaid() {
  mermaidReady ??= import(MERMAID_URL).then((m) => {
    m.default.initialize({ startOnLoad: false, securityLevel: "strict", theme: "dark", flowchart: { htmlLabels: false } });
    return m.default;
  }).catch((e) => { mermaidReady = null; throw e; });
  return mermaidReady;
}
// On any failure the diagram shows as its source in a code block, which is what Raw mode shows anyway.
async function renderMermaid(box, source, fallback) {
  box.append(el("span", "muted", "Rendering diagram…"));
  try {
    const mermaid = await loadMermaid();
    const { svg } = await mermaid.render(`mmd-${++mermaidSeq}`, source);
    const doc = new DOMParser().parseFromString(svg, "image/svg+xml"); // parsed as XML, never injected as HTML
    if (doc.querySelector("parsererror")) throw new Error("bad svg");
    box.textContent = ""; box.append(document.importNode(doc.documentElement, true));
  } catch {
    box.replaceWith(fallback);
    document.querySelectorAll(`[id^="dmmd-"]`).forEach((n) => n.remove()); // mermaid leaves error scratch nodes behind
  }
}

