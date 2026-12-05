import { el, pct } from "./util.js";

let docs = null, stack = null, messages = [], role = "support_agent", status = null;
const EXAMPLES = ["How late can I cancel without a fee?", "What is the copay for a 90-day mail order refill?", "How do I get a copy of my chart?",
  "How long do I have to appeal a denied claim?", "I can't sign in to my account", "Do you offer LASIK surgery?"];

async function refreshKb(api) {
  const r = await api.call("kb/list", {});
  if (r.ok) { docs = r.docs; stack = r.stack; }
}

function stackBar() {
  const gen = stack.generation === "claude-ready";
  return el("div", { style: "display:flex;gap:8px;flex-wrap:wrap;margin:8px 0" }, [
    el("span", { class: "badge", text: `Embedder: ${stack.embedder}` }), el("span", { class: "badge", text: `Reranker: ${stack.reranker}` }),
    el("span", { class: "badge" }, [el("span", { class: "dot", style: `background:var(--${gen ? "good" : "warn"})` }), el("span", { text: gen ? "Answers: Claude" : "Answers: retrieval-only" })]),
    el("span", { class: "badge note mono", text: `index ${stack.cfg_id}` })]);
}

function sourcesTable(m) {
  const t = el("table", { style: "margin-top:6px" });
  t.append(el("thead", {}, el("tr", {}, ["#", "Source", "Section", "RRF", "Rerank", "≥ threshold"].map((h, i) => el("th", { class: i >= 3 ? "c" : "", text: h })))));
  const tb = el("tbody");
  for (const s of m.sources) tb.append(el("tr", {}, [el("td", { text: String(s.rank) }), el("td", { text: `${s.title} v${s.version}` }),
    el("td", { text: s.section.split(">").slice(1).join(">").trim() || "—" }), el("td", { class: "c", text: s.rrf.toFixed(4) }), el("td", { class: "c", text: s.rerank.toFixed(2) }),
    el("td", { class: "c", text: s.above_threshold ? "✓" : "✕" })]));
  t.append(tb);
  return t;
}

function messageEl(m) {
  if (m.role === "user") return el("div", { style: "align-self:flex-end;max-width:80%;background:var(--wash);padding:8px 12px;border-radius:12px 12px 2px 12px" }, [el("div", { text: m.text })]);
  const modeLabel = { claude: "Claude answer", "retrieval-only": "Retrieval only", abstain: "Abstained", safety: "Safety escalation", ungrounded: "Ungrounded", pending: "Working…", error: "Error" }[m.mode] || m.mode;
  const box = el("div", { style: "align-self:flex-start;max-width:92%;border:1px solid var(--border);padding:10px 12px;border-radius:12px 12px 12px 2px;background:var(--surface)" });
  box.append(el("div", { style: "display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px" }, [el("span", { class: "badge", text: modeLabel }),
    m.cfg_id ? el("span", { class: "badge note mono", text: m.cfg_id }) : null,
    m.stale_index ? el("span", { class: "badge", text: "! index is stale: rebuild to apply new hyperparameters" }) : null]));
  box.append(el("div", { style: "white-space:pre-wrap", text: m.text }));
  if (m.note) box.append(el("div", { class: "sub", style: "margin-top:4px", text: m.note }));
  if (m.sources?.length) {
    const tm = m.timings_ms || {}, u = m.usage;
    const d = el("details", {}, [el("summary", { text: `Sources and scores (${m.sources.length}) · retrieval ${tm.retrieval ?? "?"} ms · rerank ${tm.rerank ?? "?"} ms` +
      (u ? ` · first word ${u.first_word_ms ?? "?"} ms · ${u.input_tokens}/${u.output_tokens} tokens` : "") }), sourcesTable(m)]);
    box.append(d);
  }
  return box;
}

export function renderChat(panel, ctx, api) {
  panel.replaceChildren(el("div", { class: "empty", text: "Loading knowledge base..." }));
  (async () => {
    if (!docs) await refreshKb(api);
    draw();
  })();

  function draw() {
    panel.replaceChildren();
    if (!docs) { panel.append(el("div", { class: "card err", text: "Could not reach the sandbox. Start the server with scripts/serve_dashboard.py." })); return; }
    const hint = el("div", { class: "msg", role: "status", "aria-live": "polite" });
    if (status) { hint.className = "msg " + status.cls; hint.textContent = status.text; }

    // ---------- knowledge base
    const kb = el("div", { class: "card" }, [el("h2", { text: "Knowledge base: sample files and uploads" }),
      el("div", { class: "sub", text: "Demo sandbox. Upload only synthetic .md or .txt files (up to 200 KB, 40 files). Anything that looks like PHI is rejected. Optional YAML front matter sets doc_id, title, version, effective_date, audience, access_role." }), stackBar()]);
    const t = el("table");
    t.append(el("thead", {}, el("tr", {}, ["File", "doc_id", "Ver", "Audience / role", "Chunks", "Source", ""].map((h, i) => el("th", { class: i === 2 || i === 4 ? "c" : "", text: h })))));
    const tb = el("tbody");
    for (const d of docs) {
      const rm = el("button", { type: "button", text: "Remove", "aria-label": `Remove ${d.name}` });
      rm.addEventListener("click", async () => { const r = await api.call("kb/remove", { name: d.name }); if (r.ok) { docs = r.docs; stack = r.stack; status = { cls: "ok", text: `Removed ${d.name}; index rebuilt.` }; } draw(); });
      tb.append(el("tr", {}, [el("td", { text: d.name }), el("td", { class: "mono", text: d.doc_id }), el("td", { class: "c", text: String(d.version) }),
        el("td", { text: `${d.audience} / ${d.access_role}` }), el("td", { class: "c", text: String(d.chunks) }), el("td", {}, el("span", { class: "badge", text: d.source })), el("td", {}, rm)]));
    }
    t.append(tb); kb.append(el("div", { style: "overflow-x:auto;max-height:300px;overflow-y:auto" }, t));
    const file = el("input", { type: "file", accept: ".md,.txt,text/markdown,text/plain", multiple: "", "aria-label": "Upload files" });
    const up = el("button", { type: "button", class: "primary", text: "Upload selected" });
    const reset = el("button", { type: "button", text: "Reset to sample files" });
    const rebuild = el("button", { type: "button", text: "Rebuild with current hyperparameters" });
    up.addEventListener("click", async () => {
      const out = [];
      for (const f of file.files) {
        const r = await api.call("kb/upload", { name: f.name, text: await f.text() });
        out.push(r.ok ? `${f.name}: added (${r.chunks} chunks)` : `${f.name}: ${r.errors?._ || "rejected"}`);
        if (r.ok) { docs = r.docs; stack = r.stack; }
      }
      status = { cls: out.some((x) => x.includes("added")) ? "ok" : "bad", text: out.join(" · ") || "Choose one or more files first." }; draw();
    });
    reset.addEventListener("click", async () => { const r = await api.call("kb/reset", {}); if (r.ok) { docs = r.docs; stack = r.stack; messages = []; status = { cls: "ok", text: "Back to the sample files." }; } draw(); });
    rebuild.addEventListener("click", async () => { const r = await api.call("kb/rebuild", {}); if (r.ok) { docs = r.docs; stack = r.stack; status = { cls: "ok", text: `Index rebuilt: ${r.chunks} chunks under ${r.cfg_id}.` }; } draw(); });
    kb.append(el("div", { class: "savebar" }, [file, up, reset, rebuild]), hint);
    panel.append(kb);

    // ---------- chat
    const chat = el("div", { class: "card" }, [el("h2", { text: "Chat" }),
      el("div", { class: "sub", text: "Each answer shows the retrieved passages with their fusion and rerank scores, so you can see why it answered or abstained. Emergency and dosing questions are escalated, not answered." })]);
    const roleSel = el("select", { "aria-label": "Role to ask as" }, [el("option", { value: "support_agent", text: "Ask as: support agent" }), el("option", { value: "clinical_staff", text: "Ask as: clinical staff" })]);
    roleSel.value = role; roleSel.addEventListener("change", () => { role = roleSel.value; });
    const clear = el("button", { type: "button", text: "Clear chat" });
    clear.addEventListener("click", () => { messages = []; draw(); });
    const log = el("div", { style: "display:flex;flex-direction:column;gap:10px;min-height:120px;max-height:460px;overflow-y:auto;padding:10px 0", role: "log", "aria-live": "polite" });
    if (!messages.length) log.append(el("div", { class: "sub", text: "Ask a question about the files above, or try an example." }));
    messages.forEach((m) => log.append(messageEl(m)));
    const input = el("input", { type: "text", maxlength: "500", placeholder: "Ask a question…", "aria-label": "Your question", style: "flex:1;min-width:220px" });
    const send = el("button", { type: "button", class: "primary", text: "Send" });
    const ask = async (q) => {
      q = q.trim(); if (!q) return;
      messages.push({ role: "user", text: q }, { role: "bot", mode: "pending", text: "Searching the knowledge base…" });
      send.disabled = true; input.value = ""; draw();
      const r = await api.call("chat", { question: q, role });
      messages[messages.length - 1] = r.ok ? { role: "bot", ...r } : { role: "bot", mode: "error", text: r.errors?._ || "Request failed" };
      draw();
      const l = document.querySelector('[role="log"]'); if (l) l.scrollTop = l.scrollHeight;
    };
    send.addEventListener("click", () => ask(input.value));
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") ask(input.value); });
    const chips = el("div", { style: "display:flex;gap:6px;flex-wrap:wrap;margin-top:8px" }, EXAMPLES.map((q) => {
      const b = el("button", { type: "button", text: q }); b.addEventListener("click", () => ask(q)); return b; }));
    chat.append(el("div", { style: "display:flex;gap:8px;flex-wrap:wrap;margin-top:8px" }, [roleSel, clear]), log, el("div", { class: "savebar", style: "margin-top:4px;border:0;padding-top:0" }, [input, send]), chips);
    panel.append(chat);
  }
}
