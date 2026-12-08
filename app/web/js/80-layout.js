/* ---------- user-controlled layout: collapse, resize, remembered per browser ---------- */
const DEFAULT_LAYOUT = { w: [1, 1.1, 1.4], collapsed: [false, false, false] };
let layout = (() => { try { return { ...DEFAULT_LAYOUT, ...JSON.parse(localStorage.getItem("minirag.layout")) }; } catch { return { ...DEFAULT_LAYOUT }; } })();
const zones = ["z1", "z2", "z3"].map($);
function applyLayout() {
  const col = (i) => layout.collapsed[i] ? "44px" : `minmax(0, ${layout.w[i]}fr)`;
  document.querySelector("main").style.setProperty("--cols", `${col(0)} 8px ${col(1)} 8px ${col(2)}`);
  zones.forEach((z, i) => { z.classList.toggle("collapsed", layout.collapsed[i]); z.querySelector(".zbtn").textContent = layout.collapsed[i] ? "+" : "–"; });
  try { localStorage.setItem("minirag.layout", JSON.stringify(layout)); } catch { /* storage unavailable: layout just is not remembered */ }
}
for (const b of document.querySelectorAll(".zbtn")) b.onclick = () => {
  const i = +b.dataset.z;
  if (!layout.collapsed[i] && layout.collapsed.filter(Boolean).length === 2) return; // keep at least one zone open
  layout.collapsed[i] = !layout.collapsed[i]; applyLayout();
};
for (const h of document.querySelectorAll(".handle")) {
  const i = +h.dataset.h;                                      // resizes zone i against zone i + 1
  h.ondblclick = () => { layout.w = [...DEFAULT_LAYOUT.w]; layout.collapsed = [false, false, false]; applyLayout(); };
  h.onpointerdown = (e) => {
    if (layout.collapsed[i] || layout.collapsed[i + 1]) return;
    e.preventDefault(); h.setPointerCapture(e.pointerId); h.classList.add("drag");
    const startX = e.clientX, a = layout.w[i], b = layout.w[i + 1];
    const pxPerFr = (zones[i].offsetWidth + zones[i + 1].offsetWidth) / (a + b);
    h.onpointermove = (m) => {
      const d = (m.clientX - startX) / pxPerFr, min = 0.35;
      layout.w[i] = Math.min(a + b - min, Math.max(min, a + d)); layout.w[i + 1] = a + b - layout.w[i];
      applyLayout();
    };
    h.onpointerup = () => { h.classList.remove("drag"); h.onpointermove = h.onpointerup = null; };
  };
}
applyLayout();

