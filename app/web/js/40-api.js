/* ---------- plumbing ---------- */
function showError(msg) { $("error").textContent = msg; $("error").hidden = !msg; }
function explain(status, data) {
  if (status === 429 && data.error?.code === "ERR_LLM_QUOTA") return data.error.message;
  if (status === 429) return `${data.error?.message ?? "Too many requests."} Retry in ${data.error?.retry_after_sec ?? "a few"} s.`;
  return data.error?.message ?? "Request failed";
}
async function api(url, body, method = body ? "POST" : "GET") {
  let init;
  if (body instanceof FormData) init = { method, body };
  else if (body) init = { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  else if (method !== "GET") init = { method };
  const res = await fetch(url, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(explain(res.status, data));
  return data;
}
function setProgress(label, pct = null) {
  $("progress").hidden = false; $("progress-label").textContent = label;
  if (pct === null) $("bar").removeAttribute("value"); else $("bar").value = pct;
}
function clearProgress() { $("progress").hidden = true; }
function refresh() {
  $("index-btn").disabled = state.busy || $("text").value.trim().length < 20;
  $("sample-index").disabled = $("browse-btn").disabled = state.busy;
  // Say why Ask is greyed out, in the same order the conditions are checked.
  const why = state.controller ? "" : state.busy ? "Working… wait for the current step to finish."
    : state.docs.length === 0 ? "Index a document first: paste text, upload a file or index the sample."
    : $("query").value.trim().length < 3 ? "Type a question of at least 3 characters." : "";
  $("ask-btn").disabled = !!why;
  $("ask-btn").title = why;
  $("ask-hint").textContent = why;
  $("ask-btn").textContent = state.controller ? "Stop" : "Ask";
  for (const c of document.querySelectorAll(".chip")) c.disabled = !!state.controller || state.docs.length === 0;
}
async function guarded(fn) {
  state.busy = true; showError(""); refresh();
  try { return await fn(); } catch (e) { showError(e.message); } finally { state.busy = false; clearProgress(); refresh(); }
}
function uploadWithProgress(url, form, onProgress) { // fetch() cannot report upload progress
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url); xhr.responseType = "json";
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100)); };
    xhr.upload.onload = () => onProgress(100);
    xhr.onload = () => (xhr.status >= 200 && xhr.status < 300) ? resolve(xhr.response) : reject(new Error(explain(xhr.status, xhr.response ?? {})));
    xhr.onerror = () => reject(new Error("Network error while uploading"));
    xhr.send(form);
  });
}

