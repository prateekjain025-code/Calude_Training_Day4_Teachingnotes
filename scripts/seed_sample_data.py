"""Generate SAMPLE telemetry (synthetic, deterministic) so the dashboard works before real traffic exists.
Writes dashboard/sample/{eval_runs.json,query_log.jsonl,config_changes.jsonl,index_stats.json}.
Quality and latency respond plausibly to the sampled hyperparameter changes, so the telemetry tab has a story to show.
Timestamps are relative to now."""
import json
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from rag.config import load_config  # noqa: E402
from rag.tunables import cfg_id, snapshot  # noqa: E402

out = ROOT / "dashboard" / "sample"
out.mkdir(parents=True, exist_ok=True)
rnd = random.Random(7)
now = datetime.now(timezone.utc).replace(microsecond=0)
iso = lambda d: d.isoformat(timespec="seconds")

# hyperparameter timeline: (days ago it took effect, changes, who, why)
base = snapshot(load_config(overrides=False))
base.update({"retrieval.top_k_final": 4, "chunking.child_tokens": 300, "chunking.overlap_tokens": 30,
             "retrieval.rrf_k": 60, "generation.effort": "high"})
TIMELINE = [
    (60, {"retrieval.top_k_final": 6, "chunking.child_tokens": 400, "chunking.overlap_tokens": 50},
     "priya", "Larger chunks and more context after recall dipped on fee tables"),
    (28, {"retrieval.rrf_k": 30}, "marco", "Sharper fusion: rank-1 hits were being diluted"),
    (9, {"generation.effort": "medium"}, "priya", "Cut first-word latency; quality held on golden set"),
]
snaps, cur = [(999, dict(base))], dict(base)
changes = []
for ago, ch, who, why in TIMELINE:
    before = dict(cur)
    cur = {**cur, **ch}
    snaps.append((ago, dict(cur)))
    changes.append({"ts": iso(now - timedelta(days=ago)), "actor": who, "note": why, "sample": True,
                    "changes": {k: [before[k], v] for k, v in ch.items()},
                    "before": before, "after": dict(cur), "cfg_before": cfg_id(before), "cfg_after": cfg_id(cur)})
(out / "config_changes.jsonl").write_text("".join(json.dumps(c) + "\n" for c in changes))


def cfg_at(days_ago: float) -> dict:
    return next(s for ago, s in reversed(snaps) if days_ago <= ago) if False else \
        [s for ago, s in snaps if days_ago <= ago][-1]


(out / "index_stats.json").write_text(json.dumps({
    "ts": iso(now - timedelta(days=60)), "docs": 4, "chunks": 312, "avg_chunk_tokens": 371.4, "p95_chunk_tokens": 468,
    "configured_chunk_tokens": 400, "configured_overlap_tokens": 50, "cfg_id": cfg_id(cur), "sample": True}, indent=1))

# eval runs: quality steps up with each helpful change (+ noise)
runs = []
for i in range(14):
    ago = 90 - i * (88 / 13)
    c = cfg_at(ago)
    stage = sum(1 for a, _ in snaps[1:] if ago <= a)
    recall = 0.80 + 0.045 * stage + 0.012 * (i / 13) + rnd.uniform(-0.012, 0.012)
    runs.append({"ts": iso(now - timedelta(days=ago)), "label": f"run-{i+1}", "cfg_id": cfg_id(c),
                 "recall": round(min(recall, 0.99), 3),
                 "precision": round(0.30 + 0.025 * stage + rnd.uniform(-0.01, 0.01), 3),
                 "mrr": round(0.68 + 0.05 * stage + rnd.uniform(-0.012, 0.012), 3),
                 "ndcg": round(0.72 + 0.045 * stage + rnd.uniform(-0.012, 0.012), 3),
                 "wer": round(0.095 - 0.006 * stage + rnd.uniform(-0.004, 0.004), 4),
                 "faithfulness": round(0.90 + 0.02 * stage + rnd.uniform(-0.008, 0.008), 3),
                 "n": 150, "k": c["retrieval.top_k_final"], "sample": True})
(out / "eval_runs.json").write_text(json.dumps(runs, indent=1))

Q = {"appointments_policy": ["How late can I cancel without a fee?", "What is the specialist no-show fee?",
                             "Do telehealth visits need photo ID?", "Can I reschedule online?"],
     "claims_faq": ["How long does a claim take?", "How long do I have to appeal a denial?",
                    "What is a deductible?", "Why was my claim denied?"]}
SAFETY = ["I have chest pain, what should I do?", "How much ibuprofen is a safe dose?", "I think I took an overdose"]
OFF = ["Do you cover acupuncture?", "Where is the new parking garage?", "Can I get a copy of my lab results?"]
EFFORT_TTFT = {"low": 520, "medium": 760, "high": 1180, "xhigh": 1700, "max": 2400}

rows = []
for _ in range(900):
    age = rnd.random() ** 1.4 * 90
    ts = now - timedelta(days=age, seconds=rnd.randint(0, 3600))
    c = cfg_at(age)
    r = rnd.random()
    row = {"ts": iso(ts), "cfg_id": cfg_id(c), "sample": True, "docs": [], "citations_valid": None, "top_rerank": None,
           "top_rrf": None, "retrieval_ms": None, "rerank_ms": None, "ttft_ms": None, "gen_ms": None,
           "input_tokens": None, "output_tokens": None}
    if r < 0.06:
        row.update(outcome="escalated_safety", question=rnd.choice(SAFETY), latency_ms=rnd.randint(8, 60))
    else:
        ret = int(rnd.gauss(95, 18) * (1 + c["retrieval.top_k_retrieve"] / 400))
        rer = int(rnd.gauss(180, 30) * (1 + c["retrieval.top_k_final"] / 12))
        k = c["retrieval.rrf_k"]
        top_rrf = round(2 / (k + 1) * rnd.uniform(0.55, 1.0), 5)
        if r < 0.17:
            row.update(outcome="escalated_low_confidence", question=rnd.choice(OFF), top_rerank=round(rnd.uniform(0.03, 0.19), 3),
                       retrieval_ms=ret, rerank_ms=rer, top_rrf=top_rrf, latency_ms=ret + rer + rnd.randint(5, 25))
        else:
            doc = rnd.choice(list(Q))
            ttft = max(250, int(rnd.gauss(EFFORT_TTFT[c["generation.effort"]], 160)))
            tin = int(c["retrieval.top_k_final"] * c["chunking.child_tokens"] * 1.9 + 380 + rnd.gauss(0, 60))
            tout = max(30, int(rnd.gauss(190, 55)))
            gen = int(ttft + tout / rnd.uniform(55, 80) * 1000)
            row.update(outcome="answered", question=rnd.choice(Q[doc]), docs=[doc], top_rerank=round(rnd.uniform(0.35, 0.97), 3),
                       top_rrf=top_rrf, retrieval_ms=ret, rerank_ms=rer, ttft_ms=ttft, gen_ms=gen, input_tokens=tin,
                       output_tokens=tout, latency_ms=ret + rer + gen,
                       citations_valid=rnd.random() < (0.93 + 0.04 * (1 - age / 90)))
    rows.append(row)
rows.sort(key=lambda x: x["ts"])
(out / "query_log.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
print(f"wrote {len(runs)} eval runs, {len(rows)} queries, {len(changes)} config changes to {out}")
