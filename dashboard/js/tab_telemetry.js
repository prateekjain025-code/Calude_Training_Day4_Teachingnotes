import { el, fmtDate, fmtTime, fmtMs, fmtInt, pct, DAY } from "./util.js";
import { lineChart, columnChart, seriesTable } from "./charts.js";
import { QM, perDay } from "./kpi.js";

const BUCKETS = [[0, 1000, "<1s"], [1000, 2000, "1-2s"], [2000, 3000, "2-3s"], [3000, 4000, "3-4s"], [4000, 6000, "4-6s"], [6000, Infinity, ">6s"]];
const OUTCOMES = [["answered", "Answered"], ["escalated_safety", "Escalated: safety"], ["escalated_low_confidence", "Escalated: low confidence"], ["escalated_ungrounded", "Escalated: ungrounded"]];
const SHOW = ["retrieval.top_k_final", "retrieval.rrf_k", "chunking.child_tokens", "generation.effort"];

function nBuckets(range) { return range === "7" ? 14 : range === "30" ? 15 : range === "90" ? 18 : 20; }

function bucketPts(ctx, fn) {
  const n = nBuckets(ctx.range), span = (ctx.now - ctx.start) / n, pts = [];
  for (let i = 0; i < n; i++) {
    const a = ctx.start + i * span, b = a + span - 1;
    const qs = ctx.data.queries.filter((q) => { const x = Date.parse(q.ts); return x >= a && x <= b; });
    const v = qs.length ? fn(qs, { days: span / DAY }) : null;
    if (v != null) pts.push({ t: Math.round(a + span / 2), v });
  }
  return pts;
}

function markers(ctx) {
  const label = Object.fromEntries(ctx.data.tunables.map((t) => [t.key, t.label]));
  return ctx.data.changes.map((c) => ({ ...c, t: Date.parse(c.ts) })).filter((c) => c.t >= ctx.start && c.t <= ctx.now).map((c) => ({
    t: c.t, header: `Hyperparameter change · ${fmtDate(c.t)} · ${c.cfg_after}`,
    rows: [...Object.entries(c.changes).map(([k, [a, b]]) => ({ value: `${label[k] || k}: ${a} → ${b}`, name: "" })),
           ...(c.note ? [{ value: c.note, name: `— ${c.actor}` }] : [])],
  }));
}

function chartCard(title, subtitle, build, ctx, { series, yFmt, zero = true, unitNote }) {
  const mk = markers(ctx);
  const host = el("div", { class: "chart" });
  const legend = el("div", { class: "legend" });
  if (series.length > 1) for (const s of series) legend.append(el("span", {}, [el("i", { style: `border-color:${s.color}` }), s.name]));
  if (mk.length) legend.append(el("span", {}, [el("em", { text: "◆ hyperparameter change (hover)" })]));
  const card = el("div", { class: "card" }, [el("h2", { text: title }), el("div", { class: "sub", text: subtitle }), legend, host,
    el("details", {}, [el("summary", { text: "View as table" }), seriesTable(series, yFmt)])]);
  queueMicrotask(() => lineChart(host, { series, yFmt, zero, markers: mk, aria: `${title}: line chart over time. A table view follows.`, xDomain: [ctx.start, ctx.now] }));
  return card;
}

function cfgTable(ctx) {
  const { data, qs } = ctx, groups = new Map();
  // live: the saved config; sample: the set of the newest logged query (the real config is unrelated to synthetic history)
  const activeId = data.source === "live" ? data.current_cfg_id : data.queries.at(-1)?.cfg_id;
  for (const q of qs) { if (!groups.has(q.cfg_id)) groups.set(q.cfg_id, []); groups.get(q.cfg_id).push(q); }
  const label = Object.fromEntries(data.tunables.map((t) => [t.key, t.label]));
  const t = el("table");
  t.append(el("thead", {}, el("tr", {}, [
    el("th", { text: "Hyperparameter set" }), el("th", { text: "Active" }), ...SHOW.map((k) => el("th", { class: "num", text: label[k] || k })),
    el("th", { class: "num", text: "Queries" }), el("th", { class: "num", text: "First word p50" }), el("th", { class: "num", text: "p95 latency" }),
    el("th", { class: "num", text: "Input tok" }), el("th", { class: "num", text: "Citations" }), el("th", { class: "num", text: "Escal." }),
    el("th", { class: "num", text: "Recall@k" }), el("th", { class: "num", text: "NDCG@k" })])));
  const tb = el("tbody");
  const rows = [...groups.entries()].map(([id, g]) => ({ id, g, first: Math.min(...g.map((q) => Date.parse(q.ts))), last: Math.max(...g.map((q) => Date.parse(q.ts))) }))
    .sort((a, b) => a.first - b.first);
  for (const r of rows) {
    const cfg = data.configs[r.id] || {}, runs = data.eval_runs.filter((x) => x.cfg_id === r.id), lastRun = runs.at(-1);
    tb.append(el("tr", {}, [
      el("td", {}, [el("span", { class: "mono", text: r.id }), r.id === activeId ? el("span", { class: "badge", style: "margin-left:6px", text: "current" }) : null]),
      el("td", { class: "sub", text: `${fmtDate(r.first)} - ${fmtDate(r.last)}` }),
      ...SHOW.map((k) => el("td", { class: "num", text: cfg[k] == null ? "?" : String(cfg[k]) })),
      el("td", { class: "num", text: String(r.g.length) }),
      el("td", { class: "num", text: fmtMs(QM.ttft_p50(r.g)) }), el("td", { class: "num", text: fmtMs(QM.latency_p95(r.g)) }),
      el("td", { class: "num", text: fmtInt(QM.tokens_in(r.g)) }),
      el("td", { class: "num", text: QM.citation_rate(r.g) == null ? "—" : pct(QM.citation_rate(r.g)) }),
      el("td", { class: "num", text: QM.escalation_rate(r.g) == null ? "—" : pct(QM.escalation_rate(r.g)) }),
      el("td", { class: "num", text: lastRun ? pct(lastRun.recall) : "—" }), el("td", { class: "num", text: lastRun ? lastRun.ndcg.toFixed(2) : "—" })]));
  }
  t.append(tb);
  return el("div", { style: "overflow-x:auto" }, t);
}

function changeLog(ctx) {
  const { data } = ctx, label = Object.fromEntries(data.tunables.map((t) => [t.key, t.label]));
  if (!data.changes.length) return el("div", { class: "empty", text: "No hyperparameter changes recorded yet." });
  const t = el("table");
  t.append(el("thead", {}, el("tr", {}, ["When", "Who", "Change", "Reason", "Set"].map((h) => el("th", { text: h })))));
  const tb = el("tbody");
  for (const c of [...data.changes].reverse()) tb.append(el("tr", {}, [
    el("td", { text: fmtTime(c.ts) }), el("td", { text: c.actor }),
    el("td", {}, Object.entries(c.changes).map(([k, [a, b]]) => el("div", { text: `${label[k] || k}: ${a} → ${b}` }))),
    el("td", { text: c.note || "—" }), el("td", { class: "mono", text: `${c.cfg_before} → ${c.cfg_after}` })]));
  t.append(tb);
  return el("div", { style: "overflow-x:auto" }, t);
}

function outcomes(qs) {
  const host = el("div", { class: "rows" });
  if (!qs.length) { host.append(el("div", { class: "empty", text: "No queries in this range." })); return host; }
  const rows = OUTCOMES.map(([k, name]) => ({ name, n: qs.filter((q) => q.outcome === k).length })).sort((a, b) => b.n - a.n);
  const max = Math.max(...rows.map((r) => r.n), 1);
  for (const r of rows) host.append(el("div", { class: "orow", "aria-label": `${r.name}: ${r.n} queries, ${pct(r.n / qs.length)}` }, [
    el("div", { text: r.name }),
    el("div", { class: "bar" }, [el("div", { class: "fill", style: `width:${(r.n / max) * 70}%` }), el("span", { text: `${r.n} · ${pct(r.n / qs.length, 0)}` })])]));
  return host;
}

function recent(qs) {
  if (!qs.length) return el("div", { class: "empty", text: "No queries in this range." });
  const ic = { answered: ["ok", "✓", "Answered"], escalated_safety: ["bad", "!", "Escalated: safety"], escalated_low_confidence: ["warn", "!", "Escalated: low confidence"], escalated_ungrounded: ["warn", "!", "Escalated: ungrounded"] };
  const t = el("table");
  t.append(el("thead", {}, el("tr", {}, ["Time", "Question", "Outcome", "First word", "Total", "Tokens in/out", "Set"].map((h, i) => el("th", { class: i >= 3 && i < 6 ? "num" : "", text: h })))));
  const tb = el("tbody");
  for (const q of qs.slice(-8).reverse()) {
    const [cls, glyph, lab] = ic[q.outcome] || ["na", "?", q.outcome];
    tb.append(el("tr", {}, [el("td", { text: fmtTime(q.ts) }), el("td", { text: q.question == null ? "(not logged: de-identification unavailable)" : q.question }),
      el("td", {}, el("span", { class: "status", style: "margin:0" }, [el("span", { class: "icon " + cls, "aria-hidden": "true", text: glyph }), el("span", { text: lab })])),
      el("td", { class: "num", text: fmtMs(q.ttft_ms) }), el("td", { class: "num", text: fmtMs(q.latency_ms) }),
      el("td", { class: "num", text: q.input_tokens == null ? "—" : `${fmtInt(q.input_tokens)} / ${fmtInt(q.output_tokens)}` }),
      el("td", { class: "mono", text: q.cfg_id || "" })]));
  }
  t.append(tb);
  return el("div", { style: "overflow-x:auto" }, t);
}

export function renderTelemetry(panel, ctx) {
  const { data } = ctx;
  panel.replaceChildren();
  const S1 = "var(--s1)", S2 = "var(--s2)", S3 = "var(--s3)";
  const runs = data.eval_runs.filter((r) => { const t = Date.parse(r.ts); return t >= ctx.start && t <= ctx.now; });
  const evalPts = (k) => runs.filter((r) => r[k] != null).map((r) => ({ t: Date.parse(r.ts), v: r[k] }));
  const msFmt = (v) => fmtMs(v);

  panel.append(el("h3", { text: "KPI telemetry, with hyperparameter changes marked" }));
  const charts = [
    chartCard("First-word latency", "Time to the first streamed answer token", null, ctx, { yFmt: msFmt, series: [
      { name: "p50", color: S1, pts: bucketPts(ctx, QM.ttft_p50) }, { name: "p95", color: S2, pts: bucketPts(ctx, QM.ttft_p95) }] }),
    chartCard("Throughput", "Queries per day", null, ctx, { yFmt: (v) => fmtInt(v), series: [{ name: "queries/day", color: S1, pts: bucketPts(ctx, (qs, c) => perDay(qs, c.days)) }] }),
    chartCard("Generation speed", "Output tokens per second after the first token", null, ctx, { yFmt: (v) => `${Math.round(v)}`, series: [{ name: "tok/s", color: S1, pts: bucketPts(ctx, QM.gen_tps) }] }),
    chartCard("Input tokens per query", "Prompt size sent to Claude (context + question)", null, ctx, { yFmt: (v) => fmtInt(v), series: [{ name: "input tokens", color: S1, pts: bucketPts(ctx, QM.tokens_in) }] }),
    chartCard("Retrieval and rerank time", "Average milliseconds per query", null, ctx, { yFmt: msFmt, series: [
      { name: "Retrieval", color: S1, pts: bucketPts(ctx, QM.retrieval_ms) }, { name: "Rerank", color: S2, pts: bucketPts(ctx, QM.rerank_ms) }] }),
    chartCard("Retrieval quality", "Eval runs in range. MRR and precision are in the table view below.", null, ctx, { yFmt: (v) => pct(v, 0), zero: false, series: [
      { name: "Recall@k", color: S1, pts: evalPts("recall") }, { name: "NDCG@k", color: S2, pts: evalPts("ndcg") }, { name: "Faithfulness", color: S3, pts: evalPts("faithfulness") }] }),
  ];
  panel.append(el("div", { class: "grid two", style: "margin-bottom:14px" }, charts));

  panel.append(el("div", { class: "card" }, [
    el("h2", { text: "KPIs by hyperparameter set" }),
    el("div", { class: "sub", text: "Each query is stamped with the fingerprint of the hyperparameters it ran under, so you can compare settings directly. Recall and NDCG come from the latest eval run for that set." }),
    el("div", { style: "height:8px" }), cfgTable(ctx)]));
  panel.append(el("div", { class: "card" }, [
    el("h2", { text: "Hyperparameter change log" }),
    el("div", { class: "sub", text: data.source === "sample" ? "Synthetic sample history. Edits you save in tab 2 go to the live log." : "Audit trail of every edit made in tab 2." }),
    el("div", { style: "height:8px" }), changeLog(ctx)]));

  const lat = el("div", { class: "chart" });
  panel.append(el("div", { class: "grid wide", style: "margin-bottom:14px" }, [
    el("div", { class: "card" }, [el("h2", { text: "Recent queries" }), el("div", { class: "sub", text: "Questions are de-identified before they are logged" }), el("div", { style: "height:8px" }), recent(ctx.qs)]),
    el("div", { class: "card" }, [el("h2", { text: "Query outcomes" }), el("div", { class: "sub", text: `${ctx.qs.length} queries in range` }), outcomes(ctx.qs),
      el("h2", { style: "margin-top:20px", text: "End-to-end latency" }), el("div", { class: "sub", text: "Answered queries per response-time bucket" }), lat]),
  ]));
  const answered = ctx.qs.filter((q) => q.outcome === "answered");
  queueMicrotask(() => columnChart(lat, { aria: "Answered queries by response time bucket", header: (n) => `Response ${n}`,
    buckets: BUCKETS.map(([a, b, name]) => ({ name, count: answered.filter((q) => q.latency_ms >= a && q.latency_ms < b).length })) }));
}
