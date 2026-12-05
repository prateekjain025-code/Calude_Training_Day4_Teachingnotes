import { el, pct } from "./util.js";

/* KPI rows: key, label, formatter, direction (+1 higher is better, -1 lower is better) */
const KPI_ROWS = [
  ["recall", "Recall@k (answerable)", (v) => pct(v), 1], ["precision", "Precision@k", (v) => pct(v), 1],
  ["mrr", "MRR", (v) => v.toFixed(3), 1], ["ndcg", "NDCG@k", (v) => v.toFixed(3), 1],
  ["abstain_acc", "Correctly abstains (unanswerable)", (v) => pct(v), 1], ["false_abstain", "Wrongly abstains (answerable)", (v) => pct(v), -1],
  ["retrieval_ms_p50", "Retrieval time p50", (v) => `${v.toFixed(1)} ms`, -1],
  ["chunks", "Chunks indexed", (v) => String(Math.round(v)), 0], ["avg_chunk_tokens", "Avg chunk size (tokens)", (v) => v.toFixed(0), 0],
];
const EXTRA_LABELS = { "access.clinical_staff_sees_patient_docs": "Clinical staff can read patient-facing docs" };
const fmtVal = (v) => (v == null ? "—" : typeof v === "boolean" ? (v ? "on" : "off") : String(v));

function deltaCell(row, d) {
  if (!d) return el("td", { class: "c", text: "—" });
  const [, , f0, dir] = row, sig = d.lo != null && (d.lo > 0 || d.hi < 0);
  const isPct = f0(0.5).endsWith("%");                       // percentage KPIs: show differences in points, not "%"
  const f = isPct ? (v) => (v * 100).toFixed(1) + " pts" : f0;
  const txt = (d.delta > 0 ? "+" : d.delta < 0 ? "−" : "") + f(Math.abs(d.delta));
  const better = dir === 0 || d.delta === 0 ? null : d.delta * dir > 0;
  const ci = d.lo != null ? ` [${f(d.lo).replace("-", "−")} to ${f(d.hi)}]` : "";
  const label = d.delta === 0 ? "no change" : !sig && d.lo != null ? "within noise" : better === null ? "" : better ? "better" : "worse";
  const cls = !sig && d.lo != null ? "" : better === null ? "" : better ? "delta good" : "delta bad";
  return el("td", { class: "c" }, [el("div", { class: cls, text: `${d.delta > 0 ? "▲" : d.delta < 0 ? "▼" : "▬"} ${txt}` }),
    el("div", { class: "sub", text: `${label}${ci}` })]);
}

function changeCard(cl, reg, prevReg) {
  const card = el("div", { class: "card" }, [
    el("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" }, [
      el("h2", { text: cl.version }), cl.date ? el("span", { class: "badge note", text: cl.date }) : null,
      reg?.snapshot ? el("span", { class: "badge note mono", text: reg.snapshot }) : null]),
    cl.summary ? el("div", { class: "sub", text: cl.summary }) : null]);
  if (reg && prevReg) {                       // hyperparameters that differ from the previous version, shown as chips
    const ch = Object.keys(reg.hyperparameters).filter((k) => JSON.stringify(reg.hyperparameters[k]) !== JSON.stringify(prevReg.hyperparameters[k]));
    if (ch.length) card.append(el("div", { style: "margin-top:8px;display:flex;flex-wrap:wrap;gap:6px;align-items:center" }, [
      el("span", { class: "sub", text: "Hyperparameters changed:" }),
      ...ch.map((k) => el("span", { class: "badge mono", text: `${k.split(".").pop()} ${fmtVal(prevReg.hyperparameters[k])} → ${fmtVal(reg.hyperparameters[k])}` }))]));
  }
  for (const s of cl.sections) {
    card.append(el("h3", { text: s.title }));
    card.append(el("ul", { style: "margin:0;padding-left:20px" }, s.items.map((t) => el("li", { text: t }))));
  }
  return card;
}

export function renderVersions(panel, ctx) {
  const { data } = ctx, reg = data.registry || { versions: [] }, versions = reg.versions || [];
  panel.replaceChildren();
  const byVer = Object.fromEntries(versions.map((v) => [v.version, v]));
  const latest = versions.at(-1), prev = versions.length > 1 ? versions.at(-2) : null;

  const intro = el("div", { class: "card" }, [el("h2", { text: "Versions and change log" })]);
  if (!versions.length) {
    intro.append(el("div", { class: "empty", text: "No benchmarked versions yet. Run scripts/benchmark_versions.py." }));
    panel.append(intro);
  } else {
    const g = reg.golden || {}, st = reg.stack || {};
    intro.append(el("div", { class: "sub", text: `Every version is measured on the same ${g.n} golden questions (${g.answerable} answerable, ${g.unanswerable} unanswerable) over ${reg.corpus?.docs} sample files.` }));
    intro.append(el("div", { class: "sub", style: "margin-top:4px", text: `Stack: ${st.embedder} + ${st.reranker}. ${st.note || ""}` }));
    panel.append(intro);

    // --- KPI comparison across versions
    const card = el("div", { class: "card" }, [el("h2", { text: "Key KPIs across versions" }),
      el("div", { class: "sub", text: prev ? `Delta is ${latest.version} vs ${prev.version}, paired per question, with a 95% bootstrap interval. "Within noise" means the interval includes zero.` : "Only one version is benchmarked." })]);
    const t = el("table", { style: "margin-top:8px" });
    t.append(el("thead", {}, el("tr", {}, [el("th", { text: "KPI" }), ...versions.map((v) => el("th", { class: "c", text: v.version })), prev ? el("th", { class: "c", text: `Δ ${latest.version} vs ${prev.version}` }) : null])));
    const tb = el("tbody");
    for (const row of KPI_ROWS) {
      const [k, label, f] = row;
      tb.append(el("tr", {}, [el("td", { text: label }),
        ...versions.map((v) => el("td", { class: "c", text: v.kpis.all[k] == null ? "—" : f(v.kpis.all[k]) })),
        prev ? deltaCell(row, latest.compare_prev?.metrics?.[k]) : null]));
    }
    t.append(tb);
    card.append(el("div", { style: "overflow-x:auto" }, t));
    const split = versions.every((v) => v.kpis.test);
    if (split) card.append(el("div", { class: "sub", style: "margin-top:8px",
      text: "Held-out test split (never used to choose hyperparameters): " + versions.map((v) => `${v.version} recall ${pct(v.kpis.test.recall)}, NDCG ${v.kpis.test.ndcg.toFixed(3)}`).join(" · ") }));
    card.append(el("div", { class: "sub", style: "margin-top:4px", text: "Not shown: first-word latency, tokens and answer faithfulness need live Claude calls, so they are not part of this offline benchmark. See tab 1 and tab 3 for live telemetry." }));
    panel.append(card);

    // --- by category
    const cats = Object.keys(latest.kpis.by_category || {});
    if (cats.length) {
      const cc = el("div", { class: "card" }, [el("h2", { text: "Where the change came from: by question type" }),
        el("div", { class: "sub", text: "Recall@k per category. Small categories are noisy: look at n before reading anything into a difference." })]);
      const ct = el("table", { style: "margin-top:8px" });
      ct.append(el("thead", {}, el("tr", {}, [el("th", { text: "Category" }), el("th", { class: "c", text: "n" }), ...versions.map((v) => el("th", { class: "c", text: v.version }))])));
      const cb = el("tbody");
      for (const c of cats) cb.append(el("tr", {}, [el("td", { text: c.replaceAll("_", " ") }), el("td", { class: "c", text: String(latest.kpis.by_category[c].n) }),
        ...versions.map((v) => { const m = v.kpis.by_category?.[c]; return el("td", { class: "c", text: m ? (m.recall != null ? pct(m.recall, 0) : pct(m.abstain_acc, 0) + " abstain") : "—" }); })]));
      ct.append(cb); cc.append(el("div", { style: "overflow-x:auto" }, ct)); panel.append(cc);
    }

    // --- hyperparameters across versions
    const hc = el("div", { class: "card" }, [el("h2", { text: "Hyperparameters across versions" }), el("div", { class: "sub", text: "Highlighted rows changed in at least one version." })]);
    const keys = Object.keys(latest.hyperparameters), label = { ...Object.fromEntries(data.tunables.map((x) => [x.key, x.label])), ...EXTRA_LABELS };
    const ht = el("table", { style: "margin-top:8px" });
    ht.append(el("thead", {}, el("tr", {}, [el("th", { text: "Hyperparameter" }), ...versions.map((v) => el("th", { class: "c", text: v.version }))])));
    const hb = el("tbody");
    for (const k of keys) {
      const vals = versions.map((v) => JSON.stringify(v.hyperparameters[k])), changed = new Set(vals).size > 1;
      hb.append(el("tr", { style: changed ? "background:var(--wash)" : "" }, [
        el("td", {}, [el("div", { text: label[k] || k }), el("div", { class: "mono sub", text: k })]),
        ...versions.map((v) => el("td", { class: "c", style: changed ? "font-weight:600" : "", text: fmtVal(v.hyperparameters[k]) }))]));
    }
    ht.append(hb); hc.append(el("div", { style: "overflow-x:auto" }, ht)); panel.append(hc);
  }

  // --- change log, newest first
  panel.append(el("h3", { text: "Change log" }));
  for (const cl of [...data.changelog].reverse()) {
    const i = versions.findIndex((v) => v.version === cl.version);
    panel.append(changeCard(cl, byVer[cl.version], i > 0 ? versions[i - 1] : null));
  }
  if (!data.changelog.length) panel.append(el("div", { class: "empty", text: "No CHANGELOG.md entries found." }));
}
