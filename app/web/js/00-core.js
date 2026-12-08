const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };

const state = { docs: [], active: null, texts: {}, sample: null, busy: false, controller: null, sources: {} };

