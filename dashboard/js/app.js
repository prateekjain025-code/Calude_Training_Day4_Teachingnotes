import { el, fmtTime, DAY, inWin, hideTip } from "./util.js";
import { renderCombo } from "./tab_combo.js";
import { renderParams, hasPendingEdits } from "./tab_params.js";
import { renderTelemetry } from "./tab_telemetry.js";
import { renderVersions } from "./tab_versions.js";
import { renderChat } from "./tab_chat.js";
import { renderWorkflow } from "./tab_workflow.js";

const TABS = ["combo", "params", "telemetry", "versions", "chat", "workflow"];
let DATA = null, RANGE = "30", TAB = TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "combo";

function context() {
  const now = Date.parse(DATA.generated_at);
  let start, prevStart = null, days;
  if (RANGE === "all") {
    const ts = DATA.queries.map((q) => Date.parse(q.ts)).concat(DATA.eval_runs.map((r) => Date.parse(r.ts)));
    start = ts.length ? Math.min(...ts) : now - 30 * DAY; days = Math.max(1, (now - start) / DAY);
  } else { days = Number(RANGE); start = now - days * DAY; prevStart = now - 2 * days * DAY; }
  return { data: DATA, range: RANGE, now, start, days, qs: inWin(DATA.queries, start, now),
    prevQs: prevStart == null ? null : inWin(DATA.queries, prevStart, start - 1) };
}

async function postJson(path, body) {
  try {
    const r = await fetch("api/" + path, { method: "POST", headers: { "Content-Type": "application/json", "X-Admin-Token": DATA.admin_token }, body: JSON.stringify(body) });
    return await r.json();
  } catch (e) { return { ok: false, errors: { _: "request failed: " + e.message } }; }
}
const api = { reload: () => load(true), post: (body) => postJson("hyperparams", body), call: postJson };

function render() {
  if (!DATA) return;
  hideTip();
  const live = DATA.source === "live", b = document.getElementById("source");
  b.replaceChildren(el("span", { class: "dot", style: `background:var(--${live ? "good" : "warn"})` }), el("span", { text: live ? "Live data" : "Sample data" }));
  document.getElementById("version").textContent = DATA.version || "dev";
  document.getElementById("cfgid").textContent = DATA.current_cfg_id;
  document.getElementById("updated").textContent = "Updated " + fmtTime(DATA.generated_at);
  document.getElementById("rangebar").hidden = ["params", "versions", "chat", "workflow"].includes(TAB);
  for (const t of TABS) {
    const sel = t === TAB;
    document.getElementById("tab-" + t).setAttribute("aria-selected", String(sel));
    document.getElementById("tab-" + t).tabIndex = sel ? 0 : -1;
    document.getElementById("panel-" + t).hidden = !sel;
  }
  const ctx = context(), panel = document.getElementById("panel-" + TAB);
  if (TAB === "combo") renderCombo(panel, ctx);
  else if (TAB === "params") renderParams(panel, ctx, api);
  else if (TAB === "versions") renderVersions(panel, ctx);
  else if (TAB === "chat") renderChat(panel, ctx, api);
  else if (TAB === "workflow") renderWorkflow(panel, ctx);
  else renderTelemetry(panel, ctx);
}

async function load(force = false) {
  const root = document.getElementById("panels");
  if (!force && (TAB === "chat" || (TAB === "params" && hasPendingEdits()))) return;   // never clobber an edit or a chat in progress          // never clobber an edit in progress
  root.classList.add("loading");
  try {
    const r = await fetch("dashboard.json?_=" + Date.now(), { cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    DATA = await r.json(); render();
  } catch (e) {
    if (!DATA) root.replaceChildren(el("div", { class: "card err", text: "Could not load dashboard.json (" + e.message + "). Start the server with scripts/serve_dashboard.py." }));
  } finally { root.classList.remove("loading"); }
}

function selectTab(t) { TAB = t; history.replaceState(null, "", "#" + t); render(); }
addEventListener("hashchange", () => { const t = location.hash.slice(1); if (TABS.includes(t) && t !== TAB) { TAB = t; render(); } });
const tabs = document.getElementById("tabs");
tabs.addEventListener("click", (e) => { const t = e.target.closest("[data-tab]"); if (t) selectTab(t.dataset.tab); });
tabs.addEventListener("keydown", (e) => {
  const i = TABS.indexOf(TAB), d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
  if (d) { selectTab(TABS[(i + d + TABS.length) % TABS.length]); document.getElementById("tab-" + TAB).focus(); }
});

const rangeHost = document.getElementById("range");
for (const [v, label] of [["7", "7 days"], ["30", "30 days"], ["90", "90 days"], ["all", "All time"]]) {
  const b = el("button", { type: "button", "aria-pressed": String(v === RANGE), text: label });
  b.addEventListener("click", () => { RANGE = v; rangeHost.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); render(); });
  rangeHost.append(b);
}
document.getElementById("refresh").addEventListener("click", () => load(true));
document.getElementById("theme").addEventListener("click", () => {
  const root = document.documentElement;
  const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
});
let rz; addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(() => { if (!(TAB === "params" && hasPendingEdits())) render(); }, 150); });
setInterval(() => { if (!document.hidden) load(); }, 30000);
load(true);
