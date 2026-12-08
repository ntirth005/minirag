/* Visual | Raw switch used by both the document preview and every chunk preview. */
function modeView(body, seg, text) {
  const show = (mode) => {
    body.textContent = "";
    if (mode === "raw") body.append(el("pre", "raw", text)); else body.append(markdown(text));
    for (const b of seg.children) b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
  };
  seg.textContent = "";
  for (const [mode, label] of [["visual", "Visual"], ["raw", "Raw"]]) {
    const b = el("button", "", label); b.dataset.mode = mode; b.onclick = () => show(mode); seg.append(b);
  }
  show("visual");
}

