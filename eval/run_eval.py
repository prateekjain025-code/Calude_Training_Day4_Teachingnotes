"""Real-stack retrieval eval (BGE-M3 + cross-encoder) on the sample corpus and golden set; appends a run to the dashboard
telemetry. Offline/CI use: `python eval/benchmark.py` (no model downloads). Optional WER on eval/asr_pairs.jsonl.
Faithfulness needs an LLM judge or human review and is left null here."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))
import benchmark as B  # noqa: E402
from rag.config import load_config  # noqa: E402
from rag.embeddings import make_embedder  # noqa: E402
from rag.metrics import wer  # noqa: E402
from rag.rerank import CrossEncoderReranker  # noqa: E402
from rag.telemetry import append_eval_run  # noqa: E402
from rag.tunables import cfg_id  # noqa: E402

cfg = load_config()
res = B.run_benchmark(cfg, ROOT / "data" / "sample_corpus", B.load_golden(ROOT / "eval" / "golden.jsonl"),
                      make_embedder(cfg), CrossEncoderReranker(cfg["rerank"]["model"]))
k = res["kpis"]["all"]
asr, word_err = ROOT / "eval" / "asr_pairs.jsonl", None
if asr.exists():
    pairs = [json.loads(l) for l in asr.read_text().splitlines() if l.strip()]
    word_err = sum(wer(p["ref"], p["hyp"]) for p in pairs) / len(pairs) if pairs else None
f = lambda v: "n/a" if v is None else f"{v:.3f}"       # noqa: E731
print(f"recall={f(k['recall'])} mrr={f(k['mrr'])} ndcg={f(k['ndcg'])} precision={f(k['precision'])} abstain_acc={f(k['abstain_acc'])} "
      f"false_abstain={f(k['false_abstain'])} leaks={k['leaks']} WER={f(word_err)} n={k['n']}")
if cfg.get("telemetry", {}).get("enabled"):
    append_eval_run(cfg["telemetry"]["path"], {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "label": "eval", "cfg_id": cfg_id(cfg),
        "recall": round(k["recall"], 4), "precision": round(k["precision"], 4), "mrr": round(k["mrr"], 4), "ndcg": round(k["ndcg"], 4),
        "wer": None if word_err is None else round(word_err, 4), "faithfulness": None, "n": k["n"], "k": cfg["retrieval"]["top_k_final"]})
