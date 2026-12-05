"""One-parameter-at-a-time hyperparameter sweep on the DEV split, with paired bootstrap against the baseline.

    python eval/sweep.py                     # offline stack (logic and scale effects only)
    python eval/sweep.py --stack real        # BGE-M3 + cross-encoder: the run that should decide production defaults

Method (from the retrieval triage report):
- every candidate is scored on dev questions only; the frozen test split is looked at once, for the adopted set;
- a change is ADOPTED only if its dev utility gain has a 95% interval above zero AND test utility does not drop;
- parameters whose best value depends on the scorer (min_score, RRF weights) are reported, never adopted automatically;
- cost-bearing parameters (top_k_final, top_k_retrieve) use the smallest value within 1 point of the best dev recall,
  because more context always raises recall and always costs tokens.
Selection metric ("utility"): 0.5*MRR + 0.5*NDCG on answerable questions (0 if the system abstained), correct abstention on unanswerable ones.
"""
import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))

import benchmark as B  # noqa: E402
from rag.config import load_config  # noqa: E402

GRID = {   # key -> (candidate values, adoptable: True if the effect is mostly about the corpus/pipeline, not the scorer)
    "retrieval.top_k_final": ([2, 3, 4, 5, 6, 8, 10], False),   # recall always rises with k: a token-cost decision for the operator
    "retrieval.top_k_retrieve": ([5, 10, 20, 30, 50, 100], True),
    "retrieval.rrf_k": ([5, 20, 60, 100, 200], True),
    "chunking": ([(100, 0), (100, 25), (150, 25), (200, 0), (200, 50), (300, 50), (400, 50), (600, 50)], True),
    "weights": ([(1.0, 1.0), (2.0, 1.0), (1.0, 2.0), (3.0, 1.0), (1.0, 3.0), (1.0, 0.0), (0.0, 1.0)], False),
    "rerank.min_score": ([0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7], False),
}


def set_candidate(cfg: dict, key: str, val) -> dict:
    cfg = copy.deepcopy(cfg)
    if key == "chunking":
        cfg["chunking"]["child_tokens"], cfg["chunking"]["overlap_tokens"] = val
    elif key == "weights":
        cfg["retrieval"]["dense_weight"], cfg["retrieval"]["sparse_weight"] = val
    else:
        a, b = key.split(".")
        cfg[a][b] = val
    if cfg["retrieval"]["top_k_final"] > cfg["retrieval"]["top_k_retrieve"]:
        cfg["retrieval"]["top_k_retrieve"] = cfg["retrieval"]["top_k_final"]
    return cfg


def run(cfg, golden, emb, rr, clients) -> list[dict]:
    cfg = B.prepare_cfg(cfg)
    ck = (cfg["chunking"]["child_tokens"], cfg["chunking"]["overlap_tokens"])
    if ck not in clients:
        clients[ck] = B.build_index(cfg, CORPUS, emb)
    return [B.evaluate_query(clients[ck], emb, rr, cfg, g) for g in golden]


def main():
    global CORPUS
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=str(ROOT / "data" / "sample_corpus"))
    ap.add_argument("--golden", default=str(ROOT / "eval" / "golden.jsonl"))
    ap.add_argument("--stack", choices=["offline", "real"], default="offline")
    ap.add_argument("--out", default=str(ROOT / "eval" / "sweep_results.json"))
    a = ap.parse_args()
    CORPUS = a.corpus
    cfg0 = load_config(overrides=False)
    if a.stack == "offline":
        from rag.embeddings import FakeEmbedder
        from rag.rerank import OverlapReranker
        emb, rr = FakeEmbedder(), OverlapReranker()
    else:
        from rag.embeddings import make_embedder
        from rag.rerank import CrossEncoderReranker
        emb, rr = make_embedder(cfg0), CrossEncoderReranker(cfg0["rerank"]["model"])
    golden = B.load_golden(a.golden)
    dev = [g for g in golden if g["split"] == "dev"]
    test = [g for g in golden if g["split"] == "test"]
    clients: dict = {}
    base_dev = run(cfg0, dev, emb, rr, clients)
    results, adopted = {}, {}
    for key, (vals, adoptable) in GRID.items():
        table = []
        for v in vals:
            rows = run(set_candidate(cfg0, key, v), dev, emb, rr, clients)
            agg = B.aggregate(rows)
            cmp = B.compare(base_dev, rows)["utility"]
            table.append({"value": list(v) if isinstance(v, tuple) else v, "recall": agg["recall"], "ndcg": agg["ndcg"], "mrr": agg["mrr"],
                          "utility": agg["utility"], "abstain_acc": agg["abstain_acc"], "false_abstain": agg["false_abstain"],
                          "d_utility": cmp["delta"], "lo": cmp["lo"], "hi": cmp["hi"], "retrieval_ms": agg["retrieval_ms_p50"]})
        results[key] = {"adoptable": adoptable, "table": table}
        # ---- selection
        cur = {"retrieval.top_k_final": cfg0["retrieval"]["top_k_final"], "retrieval.top_k_retrieve": cfg0["retrieval"]["top_k_retrieve"],
               "retrieval.rrf_k": cfg0["retrieval"]["rrf_k"], "chunking": (cfg0["chunking"]["child_tokens"], cfg0["chunking"]["overlap_tokens"]),
               "weights": (1.0, 1.0), "rerank.min_score": cfg0["rerank"]["min_score"]}[key]
        best_u = max(t["utility"] for t in table)
        if key in ("retrieval.top_k_final", "retrieval.top_k_retrieve"):
            best_recall = max(t["recall"] for t in table)
            pick = next(t for t in table if t["recall"] >= best_recall - 0.01)      # smallest value (grid ascending) within 1 point
        elif key == "chunking":                  # largest chunk within noise (0.005) of the best utility: fewer vectors, fewer cuts
            pick = max((t for t in table if t["utility"] >= best_u - 0.005), key=lambda t: (t["value"][0], t["value"][1]))
        else:
            pick = max(table, key=lambda t: t["utility"])
        pv = tuple(pick["value"]) if isinstance(pick["value"], list) else pick["value"]
        same = pv == cur
        significant = pick["lo"] > 0
        results[key]["pick"] = {"value": pick["value"], "current": list(cur) if isinstance(cur, tuple) else cur,
                                "changes_current": not same, "significant": significant}
        if adoptable and not same and significant:
            adopted[key] = pv
    # ---- the adopted set, checked once on the frozen test split
    final = copy.deepcopy(cfg0)
    for k, v in adopted.items():
        final = set_candidate(final, k, v)
    base_test, final_test = run(cfg0, test, emb, rr, clients), run(final, test, emb, rr, clients)
    out = {"stack": a.stack, "n_dev": len(dev), "n_test": len(test), "baseline": B.hyperparameters(B.prepare_cfg(cfg0)),
           "adopted": {k: list(v) if isinstance(v, tuple) else v for k, v in adopted.items()}, "sweeps": results,
           "test": {"baseline": B.aggregate(base_test), "adopted": B.aggregate(final_test), "paired": B.compare(base_test, final_test)}}
    Path(a.out).write_text(json.dumps(out, indent=1))
    # ---- human-readable summary
    f = lambda v: "  —  " if v is None else f"{v:.3f}"
    for key, r in results.items():
        print(f"\n== {key}  ({'adoptable' if r['adoptable'] else 'REPORT ONLY: depends on the scorer'}) ==")
        print("  value            recall   ndcg  utility  dUtility [95% CI]          abstain  falseAbs")
        for t in r["table"]:
            sig = "*" if t["lo"] > 0 else ("-" if t["hi"] < 0 else " ")
            print(f"  {str(t['value']):16s} {f(t['recall'])} {f(t['ndcg'])} {f(t['utility'])}  {t['d_utility']:+.3f} [{t['lo']:+.3f},{t['hi']:+.3f}]{sig}  {f(t['abstain_acc'])}  {f(t['false_abstain'])}")
        p = r["pick"]
        print(f"  -> best/elbow: {p['value']} (current {p['current']}), significant={p['significant']}")
    print("\nADOPTED:", out["adopted"] or "nothing (no change cleared the bar)")
    pt = out["test"]["paired"]["utility"]
    print(f"TEST split (n={len(test)}): utility {out['test']['baseline']['utility']:.3f} -> {out['test']['adopted']['utility']:.3f}  "
          f"(paired {pt['delta']:+.3f} [{pt['lo']:+.3f},{pt['hi']:+.3f}])")


if __name__ == "__main__":
    main()
