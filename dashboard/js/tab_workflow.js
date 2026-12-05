import { el, fmtTime, pct } from "./util.js";

/* Admin workflow: static steps (mirrors docs/ADMIN_WORKFLOW.md) plus live facts read from dashboard.json.
   Read-only: it never runs commands. Text goes through el(), which uses textContent. */
function steps(d) {
  const reg = d.registry || { versions: [] }, latest = reg.versions.at(-1), g = reg.golden || {}, ix = d.index_stats;
  const esc = (d.queries || []).filter((q) => String(q.outcome || "").startsWith("escalated")).length;
  return [
    { t: "Update the knowledge base", tab: null,
      what: "Add or edit Markdown with front matter (doc_id, version, effective_date, audience, access_role). A new version keeps the doc_id; older versions are superseded at index time. No real PHI.",
      cmd: ["Use tab 5 (Files & chat) to try files without touching the index"],
      live: reg.corpus ? `${reg.corpus.docs} sample files in the benchmark corpus` : null },
    { t: "Validate and re-index", tab: null,
      what: "Every golden label must match the corpus. Re-ingest when an effective date passes. Ingest recreates the collection.",
      cmd: ["python eval/benchmark.py --validate", "python scripts/ingest.py data/raw"],
      live: ix ? `Last index: ${ix.docs} docs, ${ix.chunks} chunks (${fmtTime(ix.ts)})${ix.sample ? ", sample" : ""}` : "No index stats yet" },
    { t: "Benchmark", tab: "combo",
      what: "Run tests and the retrieval benchmark. Leaks must be 0. Offline numbers are for regression only; confirm on the real stack.",
      cmd: ["python -m pytest", "python eval/benchmark.py", "python eval/benchmark.py --stack real"],
      live: latest ? `${latest.version}: recall ${pct(latest.kpis.all.recall)}, leaks ${latest.kpis.all.leaks}, on ${g.n} golden questions` : "No benchmark yet" },
    { t: "Triage and tune", tab: "params",
      what: "Run the retrieval-triage and code-triage agents (copy the previous report first; it is overwritten). Sweep on the dev split. Do not adopt scorer-dependent values from the offline stack.",
      cmd: ["python eval/sweep.py"], live: `Current config: ${d.current_cfg_id}` },
    { t: "Apply changes", tab: "params",
      what: "Edit live-tunable values in tab 2 (validated, audit-logged). Keep safety features on. Never set temperature, top_p or top_k on Claude calls.",
      cmd: [], live: `${(d.changes || []).length} logged hyperparameter changes` },
    { t: "Release", tab: "versions",
      what: "Bump VERSION, add a CHANGELOG entry, cut a snapshot, refresh the registry, then compare versions in tab 4.",
      cmd: ["python scripts/make_release.py vN", "python scripts/benchmark_versions.py"],
      live: `Current release: ${d.version}; ${reg.versions.length} benchmarked versions` },
    { t: "Monitor", tab: "telemetry",
      what: "Watch first-token latency, tokens, retrieval and rerank time, and hyperparameter-change markers. Restart the server after editing scripts or src/rag.",
      cmd: ["python scripts/serve_dashboard.py"], live: `${(d.queries || []).length} queries logged (${d.source} data)` },
    { t: "Review escalations", tab: "telemetry",
      what: "Emergency, dosing and low-confidence questions are escalated and queued in handoff/queue.jsonl. Nothing consumes the queue by default: assign an owner. Feed misses back into the golden set and the knowledge base.",
      cmd: [], live: `${esc} escalated queries in the loaded data` },
  ];
}

export function renderWorkflow(panel, ctx) {
  const { data } = ctx;
  panel.replaceChildren();
  panel.append(el("div", { class: "card" }, [el("h2", { text: "Admin workflow" }),
    el("div", { class: "sub", text: "The cycle for maintaining the knowledge base, retrieval quality and releases. Read-only guide: commands are run in a terminal from the project root with .venv/bin/python. Full text: docs/ADMIN_WORKFLOW.md." })]));
  steps(data).forEach((s, i) => {
    const card = el("div", { class: "card" }, [
      el("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" }, [
        el("span", { class: "badge note", text: `Step ${i + 1}` }), el("h3", { style: "margin:0", text: s.t }),
        s.tab ? el("a", { href: "#" + s.tab, text: "Open tab" }) : null]),
      el("div", { class: "sub", style: "margin-top:6px", text: s.what })]);
    if (s.cmd.length) card.append(el("pre", { class: "mono", style: "margin:8px 0 0;overflow-x:auto", text: s.cmd.join("\n") }));
    if (s.live) card.append(el("div", { class: "sub", style: "margin-top:6px", text: "Now: " + s.live }));
    panel.append(card);
  });
  panel.append(el("div", { class: "card" }, [el("h3", { text: "Open items" }), el("ul", { style: "margin:0;padding-left:20px" }, [
    "rerank.min_score is not calibrated on the real reranker.",
    "Admin settings can disable safety features, re-index wipes the live collection before it succeeds, and a handoff failure can mask the emergency message (triage report 2).",
    "Hard-negative, role and multi-section golden questions are too few to detect regressions."].map((t) => el("li", { text: t })))]));
}
