import { mean, percentile, pct, fmtMs, fmtInt } from "./util.js";

const answered = (qs) => qs.filter((q) => q.outcome === "answered");
const col = (qs, k) => answered(qs).map((q) => q[k]).filter((v) => v != null);

/* Query-derived metrics. Each takes a list of query records and returns a number or null. */
export const QM = {
  ttft_p50: (qs) => percentile(col(qs, "ttft_ms"), 0.5),
  ttft_p95: (qs) => percentile(col(qs, "ttft_ms"), 0.95),
  latency_p95: (qs) => percentile(answered(qs).map((q) => q.latency_ms), 0.95),
  retrieval_ms: (qs) => mean(qs.map((q) => q.retrieval_ms)),
  rerank_ms: (qs) => mean(qs.map((q) => q.rerank_ms)),
  tokens_in: (qs) => mean(col(qs, "input_tokens")),
  tokens_out: (qs) => mean(col(qs, "output_tokens")),
  top_rrf: (qs) => mean(qs.map((q) => q.top_rrf)),
  gen_tps(qs) {           // output tokens per second of streaming after the first token
    const a = answered(qs).filter((q) => q.output_tokens != null && q.gen_ms != null && q.ttft_ms != null && q.gen_ms > q.ttft_ms);
    const sec = a.reduce((s, q) => s + (q.gen_ms - q.ttft_ms) / 1000, 0);
    return sec ? a.reduce((s, q) => s + q.output_tokens, 0) / sec : null;
  },
  citation_rate(qs) {
    const a = answered(qs).filter((q) => q.citations_valid != null);
    return a.length ? a.filter((q) => q.citations_valid).length / a.length : null;
  },
  escalation_rate: (qs) => (qs.length ? qs.filter((q) => q.outcome !== "answered").length / qs.length : null),
};
export const perDay = (qs, days) => (qs.length && days ? qs.length / days : null);

export const FMT = {
  pct: (v) => pct(v), dec: (v) => v.toFixed(2), ms: fmtMs, int: fmtInt,
  perday: (v) => `${v < 10 ? v.toFixed(1) : Math.round(v)} / day`, tps: (v) => `${Math.round(v)} tok/s`,
  k: (v) => String(v), tok: (v) => `${Math.round(v)} tok`,
};

/* Tile specs. src: eval = latest eval run, query = computed over the range, cfg/index = current state. */
export const GROUPS = [
  { name: "Speed", tiles: [
    { key: "ttft_p50", label: "First-word latency (p50)", src: "query", fmt: "ms", f: QM.ttft_p50, sub: (c) => `p95 ${fmtMs(QM.ttft_p95(c.qs))}` },
    { key: "throughput", label: "Throughput", src: "query", fmt: "perday", f: (qs, c) => perDay(qs, c.days), sub: (c) => `${c.qs.length} queries in range` },
    { key: "gen_tps", label: "Generation speed", src: "query", fmt: "tps", f: QM.gen_tps, sub: () => "after the first token" },
    { key: "latency_p95", label: "End-to-end latency (p95)", src: "query", fmt: "ms", f: QM.latency_p95,
      sub: (c) => `avg retrieve ${fmtMs(QM.retrieval_ms(c.qs))} + rerank ${fmtMs(QM.rerank_ms(c.qs))}` },
  ] },
  { name: "Retrieval & ranking", tiles: [
    { key: "recall", label: "Recall@k", src: "eval", fmt: "pct" },
    { key: "precision", label: "Precision@k", src: "eval", fmt: "pct" },
    { key: "mrr", label: "MRR", src: "eval", fmt: "dec" },
    { key: "ndcg", label: "NDCG@k (ranking)", src: "eval", fmt: "dec" },
  ] },
  { name: "Fusion & index", tiles: [
    { key: "rrf", label: "RRF k", src: "cfg", fmt: "k", f: QM.top_rrf,
      sub: (c) => { const v = QM.top_rrf(c.qs); return v == null ? "" : `avg top fused score ${v.toFixed(4)}`; } },
    { key: "chunk_size", label: "Chunk size (avg)", src: "index", fmt: "tok" },
  ] },
  { name: "Tokens", tiles: [
    { key: "tokens_in", label: "Input tokens / query", src: "query", fmt: "int", f: QM.tokens_in, sub: (c) => `output ${fmtInt(QM.tokens_out(c.qs))} / query` },
  ] },
  { name: "Answer safety", tiles: [
    { key: "faithfulness", label: "Faithfulness", src: "eval", fmt: "pct" },
    { key: "citation_rate", label: "Citation rate", src: "query", fmt: "pct", f: QM.citation_rate, sub: () => "answers with valid [n] citations" },
    { key: "escalation_rate", label: "Escalation rate", src: "query", fmt: "pct", f: QM.escalation_rate, sub: () => "safety + low confidence" },
  ] },
  { name: "Voice channel (ASR)", tiles: [
    { key: "wer", label: "Word error rate", src: "eval", fmt: "pct" },
  ] },
];

export function status(targets, key, v, fmt) {
  const t = targets[key];
  if (!t || (t.min == null && t.max == null)) return null;
  if (v == null) return { cls: "na", icon: "?", text: "Not measured" };
  const f = FMT[fmt];
  const ok = (t.min == null || v >= t.min) && (t.max == null || v <= t.max);
  const range = t.min != null && t.max != null;
  const tgt = range ? `${pct(t.min, 0)}-${pct(t.max, 0)}` : t.min != null ? `≥ ${f(t.min)}` : `≤ ${f(t.max)}`;
  if (range) return ok ? { cls: "ok", icon: "✓", text: `Within target ${tgt}` } : { cls: "warn", icon: "!", text: `Outside target ${tgt}` };
  return ok ? { cls: "ok", icon: "✓", text: `On target ${tgt}` } : { cls: "bad", icon: "✕", text: `${t.max != null ? "Above" : "Below"} target ${tgt}` };
}
