import { el, fmtMs, DAY } from "./util.js";
import { sparkline } from "./charts.js";
import { GROUPS, FMT, status } from "./kpi.js";

const KPI_BY_STEP = { 1: "Faithfulness, citation rate", 2: "Chunk size, recall@k", 3: "Precision@k",
  4: "Recall@k, NDCG@k", 5: "RRF k, MRR, p95 latency", 6: "First-word latency, throughput" };
const COMBO = { A: "Self-hosted", B: "Managed", C: "Minimal infra" };

function bucketSpark(t, ctx, n = 12) {
  const span = (ctx.now - ctx.start) / n, out = [];
  for (let i = 0; i < n; i++) {
    const a = ctx.start + i * span, b = a + span - 1;
    const qs = ctx.data.queries.filter((q) => { const x = Date.parse(q.ts); return x >= a && x <= b; });
    out.push(t.f(qs, { days: span / DAY }));
  }
  return out;
}

function tileData(t, ctx) {
  const { data } = ctx;
  let value = null, delta = null, deltaTxt = "", spark = [], sub = "";
  if (t.src === "eval") {
    const runs = data.eval_runs, vals = runs.map((r) => r[t.key]);
    const idx = vals.map((v, i) => (v != null ? i : -1)).filter((i) => i >= 0);
    if (idx.length) {
      value = vals[idx.at(-1)];
      if (idx.length > 1) delta = value - vals[idx.at(-2)];
      deltaTxt = "vs previous run";
      spark = vals.slice(-12);
      const r = runs[idx.at(-1)];
      sub = `${r.label || "run"} · k=${r.k} · n=${r.n}`;
    } else sub = "needs an eval run" + (t.key === "wer" ? " with eval/asr_pairs.jsonl" : t.key === "faithfulness" ? " + judge" : "");
  } else if (t.src === "query") {
    value = t.f(ctx.qs, { days: ctx.days });
    if (ctx.prevQs) { const p = t.f(ctx.prevQs, { days: ctx.days }); if (value != null && p != null) { delta = value - p; deltaTxt = `vs prior ${ctx.range} days`; } }
    spark = bucketSpark(t, ctx);
    sub = t.sub ? t.sub({ qs: ctx.qs }) : "";
  } else if (t.src === "cfg") {
    value = data.tunables.find((x) => x.key === "retrieval.rrf_k")?.value ?? null;
    spark = bucketSpark(t, ctx);
    sub = t.sub({ qs: ctx.qs });
  } else if (t.src === "index") {
    const s = data.index_stats;
    if (s) { value = s.avg_chunk_tokens; sub = `configured ${s.configured_chunk_tokens} · overlap ${s.configured_overlap_tokens} · ${s.chunks} chunks`; }
    else sub = "run scripts/ingest.py";
  }
  return { value, delta, deltaTxt, spark, sub };
}

function deltaText(fmt, d) {
  const mag = Math.abs(d), sign = d > 0 ? "+" : "−";
  if (fmt === "pct") return `${sign}${(mag * 100).toFixed(1)} pts`;
  if (fmt === "dec") return `${sign}${mag.toFixed(2)}`;
  if (fmt === "ms") return `${sign}${Math.round(mag)} ms`;
  if (fmt === "perday") return `${sign}${mag.toFixed(1)} / day`;
  if (fmt === "tps") return `${sign}${mag.toFixed(1)} tok/s`;
  return `${sign}${Math.round(mag)}`;
}

function tile(t, ctx) {
  const tg = ctx.data.targets[t.key] || {}, f = FMT[t.fmt];
  const d = tileData(t, ctx);
  const goodDir = tg.min != null && tg.max == null ? 1 : tg.max != null && tg.min == null ? -1 : 0;
  let dEl = el("div", { class: "delta", text: " " });
  if (d.delta != null) {
    const txt = deltaText(t.fmt, d.delta), flat = /^[+−]0(\.0+)?( |$)/.test(txt);
    const cls = goodDir === 0 || flat ? "" : d.delta * goodDir > 0 ? "good" : "bad";
    dEl = el("div", { class: "delta " + cls, text: flat ? `▬ no change ${d.deltaTxt}` : `${d.delta > 0 ? "▲" : "▼"} ${txt} ${d.deltaTxt}` });
  }
  const st = status(ctx.data.targets, t.key, d.value, t.fmt);
  return el("div", { class: "card tile" }, [
    el("div", { class: "label", text: t.label }),
    el("div", { class: "value", text: d.value == null ? "—" : f(d.value) }),
    dEl,
    d.sub ? el("div", { class: "tsub", text: d.sub }) : null,
    st ? el("div", { class: "status" }, [el("span", { class: "icon " + st.cls, "aria-hidden": "true", text: st.icon }), el("span", { text: st.text })]) : null,
    sparkline(d.spark),
  ]);
}

function bestCard(data) {
  const rec = data.stack.recommended;
  const card = el("div", { class: "card" }, [
    el("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" }, [
      el("h2", { text: "Best combination of the 6 steps" }),
      rec ? el("span", { class: "badge", text: `✓ Combination ${rec}: ${COMBO[rec] || ""}` }) : null,
    ]),
    el("div", { class: "sub", text: "Parsed from METRICS.md section 4. The KPIs on the right are the ones that show whether each step is working." }),
  ]);
  if (!data.best.length) { card.append(el("div", { class: "empty", text: "No recommended-combination table found in METRICS.md." })); return card; }
  const t = el("table", { style: "margin-top:8px" });
  t.append(el("thead", {}, el("tr", {}, ["Step", "Choice", "Primary KPIs"].map((h) => el("th", { text: h })))));
  const tb = el("tbody");
  for (const r of data.best) tb.append(el("tr", {}, [el("td", { text: r.step }), el("td", { text: r.choice }), el("td", { text: KPI_BY_STEP[parseInt(r.step, 10)] || "" })]));
  t.append(tb);
  card.append(el("div", { style: "overflow-x:auto" }, t));
  return card;
}

function stackCard(data) {
  const { criteria, scores, recommended } = data.stack;
  const card = el("details", { class: "card", open: "" }, [el("summary", { text: "Compared combinations (scores 1-5, 5 = best; judgments, not benchmarks)" })]);
  if (!criteria.length) { card.append(el("div", { class: "empty", text: "No score table found in METRICS.md." })); return card; }
  const fills = [["var(--seq1)", "#0b0b0b"], ["var(--seq2)", "#0b0b0b"], ["var(--seq3)", "#0b0b0b"], ["var(--seq4)", "#fff"], ["var(--seq5)", "#fff"]];
  const keys = ["A", "B", "C"].filter((k) => scores[k]?.length);
  const t = el("table", { style: "margin-top:8px" });
  t.append(el("thead", {}, el("tr", {}, [el("th", { text: "Criterion" }), ...keys.map((k) =>
    el("th", { class: "c" + (k === recommended ? " rec" : ""), text: `${k}: ${COMBO[k]}${k === recommended ? " ✓ Recommended" : ""}` }))])));
  const tb = el("tbody");
  criteria.forEach((c, i) => tb.append(el("tr", {}, [el("td", { text: c }), ...keys.map((k) => {
    const v = scores[k][i], f = fills[Math.min(4, Math.max(0, v - 1))];
    return el("td", { class: "heat", style: `background:${f[0]};color:${f[1]}`, text: String(v) });
  })])));
  const total = (k, w) => scores[k].reduce((a, v, i) => a + v * (w && /privacy/i.test(criteria[i]) ? 2 : 1), 0);
  tb.append(el("tr", { class: "tot" }, [el("td", { text: `Total (of ${criteria.length * 5})` }), ...keys.map((k) => el("td", { class: "c", text: String(total(k)) }))]));
  if (criteria.some((c) => /privacy/i.test(c)))
    tb.append(el("tr", { class: "tot" }, [el("td", { text: `Privacy weighted ×2 (of ${criteria.length * 5 + 5})` }), ...keys.map((k) => el("td", { class: "c", text: String(total(k, true)) }))]));
  t.append(tb);
  card.append(el("div", { style: "overflow-x:auto" }, t));
  card.append(el("div", { class: "sub", style: "margin-top:8px", text: "The recommendation is not simply the highest total: it also weighs retrieval quality, scale, and keeping PHI in-house. See METRICS.md." }));
  return card;
}

export function renderCombo(panel, ctx) {
  panel.replaceChildren(bestCard(ctx.data));
  for (const g of GROUPS) {
    panel.append(el("h3", { text: g.name }));
    panel.append(el("div", { class: "grid kpis" }, g.tiles.map((t) => tile(t, ctx))));
  }
  panel.append(el("div", { style: "height:16px" }), stackCard(ctx.data));
  if (ctx.data.source === "sample")
    panel.append(el("div", { class: "sub", text: "Query and eval KPIs above are synthetic sample data. RRF k comes from your real config." }));
}
