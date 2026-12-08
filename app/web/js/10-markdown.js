/* ---------- small, XSS-safe Markdown renderer (DOM nodes only, never innerHTML) ---------- */
function inline(parent, s) {
  const re = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*)/g;
  let last = 0, m;
  while ((m = re.exec(s))) {
    parent.append(s.slice(last, m.index));
    const t = m[0];
    if (t[0] === "`") parent.append(el("code", "", t.slice(1, -1)));
    else if (t.startsWith("**")) parent.append(el("strong", "", t.slice(2, -2)));
    else parent.append(el("em", "", t.slice(1, -1)));
    last = m.index + t.length;
  }
  parent.append(s.slice(last));
}
function cells(line) { return line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim()); }
function markdown(src) {
  const root = el("div", "md");
  const lines = src.replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const ln = lines[i];
    const fence = /^\s*(```|~~~)\s*([\w+-]*)/.exec(ln);
    if (fence) {
      const buf = []; i++;
      while (i < lines.length && !lines[i].trim().startsWith(fence[1])) buf.push(lines[i++]);
      i++;
      const pre = el("pre"); // also the fallback for Mermaid if the renderer cannot load or the diagram is invalid
      if (fence[2]) pre.append(el("span", "lang", fence[2]));
      pre.append(el("code", "", buf.join("\n")));
      if (fence[2].toLowerCase() === "mermaid") { const box = el("div", "diagram"); root.append(box); renderMermaid(box, buf.join("\n"), pre); }
      else root.append(pre);
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(ln);
    if (h) { const n = el("h" + Math.min(h[1].length, 4)); inline(n, h[2]); root.append(n); i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(ln) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const table = el("table"), head = el("tr");
      for (const c of cells(ln)) { const th = el("th"); inline(th, c); head.append(th); }
      table.append(head); i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
        const tr = el("tr");
        for (const c of cells(lines[i++])) { const td = el("td"); inline(td, c); tr.append(td); }
        table.append(tr);
      }
      root.append(table); continue;
    }
    const li = /^\s*([-*]|\d+\.)\s+(.*)$/.exec(ln);
    if (li) {
      const list = el(/\d/.test(li[1]) ? "ol" : "ul");
      while (i < lines.length && (/^\s*([-*]|\d+\.)\s+(.*)$/.exec(lines[i]))) {
        const item = el("li"); inline(item, /^\s*(?:[-*]|\d+\.)\s+(.*)$/.exec(lines[i++])[1]); list.append(item);
      }
      root.append(list); continue;
    }
    if (/^>\s?/.test(ln)) {
      const q = el("blockquote"); const buf = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, ""));
      inline(q, buf.join(" ")); root.append(q); continue;
    }
    if (!ln.trim()) { i++; continue; }
    const buf = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|\s*(```|~~~)|\s*([-*]|\d+\.)\s|>)/.test(lines[i]) && !/^\s*\|.*\|\s*$/.test(lines[i])) buf.push(lines[i++]);
    if (!buf.length) { buf.push(lines[i++]); }
    const p = el("p"); inline(p, buf.join(" ")); root.append(p);
  }
  return root;
}

