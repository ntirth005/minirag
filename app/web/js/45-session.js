/* ---------- session countdown and LLM budget (header) ---------- */
// The session is a signed cookie, so nothing is stored for it. The server reports how many seconds are left;
// the browser only counts down. It never sends a delete request for an expired session: the cookie is no
// longer valid by then. Expired data is already invisible to every query, and the server removes it.
const session = { endsAt: 0, used: null, limit: null, timer: null, expiring: false };

function clock(seconds) {
  const h = Math.floor(seconds / 3600), m = Math.floor((seconds % 3600) / 60), s = seconds % 60;
  const mm = String(m).padStart(2, "0"), ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}
function renderSession() {
  const left = Math.max(0, Math.round((session.endsAt - Date.now()) / 1000));
  $("clock").textContent = session.endsAt ? clock(left) : "--:--";
  $("session").classList.toggle("warn", session.endsAt > 0 && left <= 300);
  const known = session.used !== null && session.limit !== null;
  $("llm-count").textContent = known ? `${session.used}/${session.limit}` : session.limit ? `–/${session.limit}` : "–";
  $("session").classList.toggle("spent", known && session.used >= session.limit);
  $("session").title = `Everything you index is deleted when this timer ends. AI answers used: a question the confidence gate refuses is free; only questions that reach the language model count.`;
  if (session.endsAt && left === 0 && !session.expiring) onSessionExpired();
}
async function loadSession() {
  const d = await api("/api/session");
  session.endsAt = Date.now() + d.seconds_left * 1000;
  session.used = d.llm_calls_used; session.limit = d.llm_calls_limit;
  session.expiring = false;
  renderSession();
  if (!session.timer) session.timer = setInterval(renderSession, 1000);
}
function setUsage(u) { session.used = u.llm_calls_used; session.limit = u.llm_calls_limit; renderSession(); }
async function onSessionExpired() {
  session.expiring = true;
  state.docs = []; state.texts = {}; state.active = null;
  $("answer-wrap").hidden = true; $("doc-preview").hidden = true; $("chunks").textContent = "";
  $("chunk-summary").textContent = "Select a document to inspect its chunks.";
  try { await loadSession(); } catch { session.expiring = false; session.endsAt = 0; }
  await loadDocs();
  $("status").textContent = "Your session expired and its documents were deleted. A new one has started.";
  refresh();
}
