"""Retrieval benchmark: runs a version of the pipeline against the sample corpus and the golden set.

Self-contained on purpose: it only uses APIs that exist in every released version (config loader, load_dir,
index_documents, retrieve_context), so the SAME corpus and golden set can score v1, v2, ... for a fair comparison:

    python eval/benchmark.py --src /path/to/extracted/version --out result.json      # offline stack
    python eval/benchmark.py --stack real                                            # BGE-M3 + cross-encoder

The offline stack (hashed bag-of-words embeddings + word-overlap reranker) exercises the pipeline logic, filters,
chunking and fusion. It is NOT a proxy for BGE-M3 or a cross-encoder: absolute scores and abstention thresholds do not transfer.

Metrics (per question, then averaged):
- relevance is by passage: doc_id matches, the section heading matches, and the expected text occurs in the section;
  each expected passage counts once, so duplicate chunks of one section cannot inflate NDCG.
- recall@k, MRR, NDCG@k, precision@k on answerable questions (precision is capped by the number of relevant passages);
- abstention: an unanswerable question is handled correctly when no hit reaches rerank.min_score; an answerable question
  that falls below it is a false abstention;
- leakage: returned hits that violate a question's `must_not` (a restricted document or a superseded version).
"""
import argparse
import copy
import hashlib
import json
import math
import random
import re
import statistics
import sys
import time
from pathlib import Path

if __name__ == "__main__":                      # must run before `import rag` so a snapshot's code is the one measured
    _src = Path(__file__).resolve().parents[1]
    for _i, _a in enumerate(sys.argv):
        if _a == "--src":
            _src = Path(sys.argv[_i + 1]).resolve()
    sys.path.insert(0, str(_src / "src"))

from qdrant_client import QdrantClient  # noqa: E402

from rag.config import load_config  # noqa: E402
from rag.ingest.loader import load_dir  # noqa: E402
from rag.pipeline import index_documents, retrieve_context  # noqa: E402

CATEGORIES = ["lookup", "paraphrase", "numeric", "hard_negative", "multi_section", "version", "role", "unanswerable"]
HYPER_KEYS = ["retrieval.top_k_retrieve", "retrieval.top_k_final", "retrieval.rrf_k", "retrieval.dense_weight",
              "retrieval.sparse_weight", "retrieval.hnsw_ef", "rerank.min_score", "chunking.child_tokens",
              "chunking.overlap_tokens", "generation.effort", "generation.max_tokens"]
STOP = set("a an the of to in on for and or is are do does can i my me you your what how when who which with at be it this that if as by from".split())


# ------------------------------------------------------------------ helpers
def get_path(cfg: dict, key: str):
    cur = cfg
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def hyperparameters(cfg: dict) -> dict:
    hp = {k: get_path(cfg, k) for k in HYPER_KEYS}
    vis = get_path(cfg, "access.role_visibility") or {}
    hp["access.clinical_staff_sees_patient_docs"] = "support_agent" in vis.get("clinical_staff", [])
    return hp


def load_golden(path) -> list[dict]:
    return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]


def sha(paths) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(Path(p).name.encode())
        h.update(Path(p).read_bytes())
    return h.hexdigest()[:12]


def corpus_files(corpus_dir) -> list[Path]:
    return sorted(Path(corpus_dir).glob("*.md"))


def _tokens(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9$%]+", s.lower()) if w not in STOP}


def ndcg(rels: list[int], n_relevant: int) -> float:
    dcg = sum(r / math.log2(i + 2) for i, r in enumerate(rels))
    ideal = sum(1 / math.log2(i + 2) for i in range(min(n_relevant, len(rels))))
    return dcg / ideal if ideal else 0.0


# ------------------------------------------------------------------ golden-set validation
def validate_golden(golden: list[dict], corpus_dir, visibility: dict | None = None) -> dict:
    """Check every label against the corpus. Returns {problems:[...], overlap:{category: mean question/section token overlap}}."""
    from rag.chunking import chunk_document
    from rag.pipeline import mark_superseded
    vis = visibility or {"support_agent": ["support_agent", "public"], "clinical_staff": ["clinical_staff", "support_agent", "public"]}
    docs = {}
    for d in mark_superseded(load_dir(corpus_dir)):
        if d.meta.get("status") == "superseded" or str(d.meta.get("effective_date", "")) > time.strftime("%Y-%m-%d"):
            continue                                 # superseded or future-dated versions are not valid answer targets
        docs[d.doc_id] = d
    sections = {}                                    # doc_id -> [(heading, parent_text)]
    for did, d in docs.items():
        seen = {}
        for c in chunk_document(did, d.text, d.meta, 400, 50):
            seen[c.parent_id] = (c.section_path.split(">")[-1].strip(), c.parent_text)
        sections[did] = list(seen.values())
    problems, seen_q, overlap = [], set(), {}
    for g in golden:
        gid = g.get("id", "?")
        if g.get("category") not in CATEGORIES:
            problems.append(f"{gid}: unknown category {g.get('category')!r}")
        if g.get("role") not in vis:
            problems.append(f"{gid}: unknown role {g.get('role')!r}")
        if g.get("split") not in ("dev", "test"):
            problems.append(f"{gid}: split must be dev or test")
        key = (g["q"].strip().lower(), g.get("role"))
        if key in seen_q:
            problems.append(f"{gid}: duplicate question for the same role")
        seen_q.add(key)
        exp = g.get("expect", [])
        if g.get("category") == "unanswerable" and exp:
            problems.append(f"{gid}: unanswerable question has expected passages")
        if not exp and g.get("category") not in ("unanswerable", "role"):
            problems.append(f"{gid}: answerable category has no expected passage")
        for e in exp:
            d = docs.get(e["doc_id"])
            if d is None:
                problems.append(f"{gid}: expected doc {e['doc_id']} does not exist (or only as a superseded version)")
                continue
            if d.meta.get("access_role") not in vis.get(g.get("role"), []):
                problems.append(f"{gid}: role {g.get('role')} cannot see {e['doc_id']} (access_role {d.meta.get('access_role')})")
            hit = [t for h, t in sections[e["doc_id"]] if h == e["section"] and e["text"] in t]
            if not hit:
                problems.append(f"{gid}: no section '{e['section']}' in {e['doc_id']} contains {e['text']!r}")
            else:
                overlap.setdefault(g["category"], []).append(len(_tokens(g["q"]) & _tokens(hit[0])) / max(len(_tokens(g["q"])), 1))
        for m in g.get("must_not", []):
            if m["doc_id"] not in {d.doc_id for d in load_dir(corpus_dir)}:
                problems.append(f"{gid}: must_not doc {m['doc_id']} does not exist")
    return {"problems": problems, "overlap": {k: round(statistics.mean(v), 2) for k, v in overlap.items()}}


# ------------------------------------------------------------------ running
def _matches(hit: dict, e: dict) -> bool:
    return (hit["doc_id"] == e["doc_id"] and e["section"].lower() in hit["section_path"].split(">")[-1].lower()
            and e["text"] in hit["parent_text"])


def _violates(hit: dict, m: dict) -> bool:
    return hit["doc_id"] == m["doc_id"] and ("version" not in m or int(hit["version"] or 0) == int(m["version"]))


def evaluate_query(client, embedder, reranker, cfg, item: dict) -> dict:
    t0 = time.perf_counter()
    top = retrieve_context(client, embedder, reranker, cfg, item["q"], item["role"])
    ms = (time.perf_counter() - t0) * 1000
    exp = item.get("expect", [])
    matched, rels = set(), []
    for h in top:
        r = 0
        for i, e in enumerate(exp):
            if i not in matched and _matches(h, e):
                matched.add(i)
                r = 1
                break
        rels.append(r)
    best = top[0]["rerank"] if top else None
    rank = next((i + 1 for i, r in enumerate(rels) if r), None)
    return {"id": item["id"], "category": item["category"], "split": item["split"], "role": item["role"], "answerable": bool(exp),
            "hit": int(rank is not None), "rr": 1 / rank if rank else 0.0, "ndcg": ndcg(rels, len(exp)) if exp else None,
            "precision": sum(rels) / len(top) if top else 0.0,
            "abstained": best is None or best < cfg["rerank"]["min_score"], "best_score": best,
            "leaks": sum(1 for h in top for m in item.get("must_not", []) if _violates(h, m)),
            "retrieval_ms": ms, "top": [f"{h['doc_id']}/{h['section_path'].split('>')[-1].strip()}" for h in top[:3]]}


def utility(r: dict) -> float:
    """One number per question for model selection. Answerable: ranking quality (0.5*MRR + 0.5*NDCG), but ZERO if the
    system abstained, because refusing a question that has an answer delivers nothing. Unanswerable: 1 if it abstained.
    (An earlier version ignored abstention on answerable questions and so rewarded blanket refusal.)"""
    if r["answerable"]:
        return 0.0 if r["abstained"] else 0.5 * r["rr"] + 0.5 * (r["ndcg"] or 0.0)
    return float(r["abstained"])


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def aggregate(rows: list[dict]) -> dict:
    ans, un = [r for r in rows if r["answerable"]], [r for r in rows if not r["answerable"]]
    return {"n": len(rows), "n_answerable": len(ans), "n_unanswerable": len(un),
            "recall": mean(r["hit"] for r in ans), "mrr": mean(r["rr"] for r in ans), "ndcg": mean(r["ndcg"] for r in ans),
            "precision": mean(r["precision"] for r in ans), "false_abstain": mean(float(r["abstained"]) for r in ans),
            "abstain_acc": mean(float(r["abstained"]) for r in un), "leaks": sum(r["leaks"] for r in rows),
            "utility": mean(utility(r) for r in rows),
            "retrieval_ms_p50": statistics.median(r["retrieval_ms"] for r in rows) if rows else None}


def summarize(rows: list[dict]) -> dict:
    out = {"all": aggregate(rows), "dev": aggregate([r for r in rows if r["split"] == "dev"]),
           "test": aggregate([r for r in rows if r["split"] == "test"]), "by_category": {}}
    for c in CATEGORIES:
        sub = [r for r in rows if r["category"] == c]
        if sub:
            a = aggregate(sub)
            out["by_category"][c] = {k: a[k] for k in ("n", "recall", "mrr", "ndcg", "abstain_acc", "leaks")}
    return out


def build_index(cfg: dict, corpus_dir, embedder) -> QdrantClient:
    cfg["privacy"]["deidentify"] = False        # synthetic corpus: skip PHI scrubbing so the benchmark never needs Presidio
    client = QdrantClient(":memory:")
    index_documents(client, embedder, cfg, load_dir(corpus_dir))
    return client


def prepare_cfg(cfg: dict) -> dict:
    cfg = copy.deepcopy(cfg)
    cfg["privacy"]["deidentify"] = False
    cfg.setdefault("telemetry", {})["enabled"] = False
    cfg["qdrant"]["collection"] = "bench"
    return cfg


def run_benchmark(cfg: dict, corpus_dir, golden: list[dict], embedder, reranker, client=None) -> dict:
    cfg = prepare_cfg(cfg)
    client = client or build_index(cfg, corpus_dir, embedder)
    rows = [evaluate_query(client, embedder, reranker, cfg, g) for g in golden]
    texts = [p.payload["text"] for p in client.scroll("bench", limit=10_000, with_payload=True)[0]]
    return {"hyperparameters": hyperparameters(cfg), "kpis": summarize(rows), "rows": rows,
            "index": {"chunks": len(texts), "avg_chunk_tokens": round(sum(len(t.split()) for t in texts) / max(len(texts), 1), 1)}}


# ------------------------------------------------------------------ paired bootstrap
METRICS = {   # name -> (per-row value or None to skip, direction note)
    "recall": lambda r: float(r["hit"]) if r["answerable"] else None, "mrr": lambda r: r["rr"] if r["answerable"] else None,
    "ndcg": lambda r: r["ndcg"] if r["answerable"] else None, "precision": lambda r: r["precision"] if r["answerable"] else None,
    "abstain_acc": lambda r: float(r["abstained"]) if not r["answerable"] else None,
    "false_abstain": lambda r: float(r["abstained"]) if r["answerable"] else None, "utility": utility,
}


def compare(rows_a: list[dict], rows_b: list[dict], n_boot: int = 2000, seed: int = 7) -> dict:
    """Paired bootstrap of (B - A) per metric over questions both runs answered. Returns {metric: {delta, lo, hi}}."""
    a = {r["id"]: r for r in rows_a}
    ids = [r["id"] for r in rows_b if r["id"] in a]
    rng = random.Random(seed)
    out = {}
    for name, f in METRICS.items():
        pairs = [(f(a[i]), f(next(r for r in rows_b if r["id"] == i))) for i in ids]
        pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
        if not pairs:
            continue
        d = [y - x for x, y in pairs]
        boots = sorted(sum(d[rng.randrange(len(d))] for _ in d) / len(d) for _ in range(n_boot))
        out[name] = {"delta": sum(d) / len(d), "lo": boots[int(0.025 * n_boot)], "hi": boots[int(0.975 * n_boot) - 1]}
    return out


# ------------------------------------------------------------------ CLI
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=None, help="root of a version to measure (default: this repo)")
    ap.add_argument("--corpus", default="data/sample_corpus")
    ap.add_argument("--golden", default="eval/golden.jsonl")
    ap.add_argument("--stack", choices=["offline", "real"], default="offline")
    ap.add_argument("--out", default=None)
    ap.add_argument("--validate", action="store_true", help="only validate the golden set against the corpus")
    a = ap.parse_args()
    root = Path(a.src).resolve() if a.src else Path(__file__).resolve().parents[1]
    golden = load_golden(a.golden)
    if a.validate:
        v = validate_golden(golden, a.corpus)
        print(json.dumps(v, indent=1))
        sys.exit(1 if v["problems"] else 0)
    cfg = load_config(root / "config.yaml")
    if a.stack == "offline":
        from rag.embeddings import FakeEmbedder
        from rag.rerank import OverlapReranker
        emb, rr, label = FakeEmbedder(), OverlapReranker(), {"embedder": "offline lexical (hashed words)", "reranker": "offline word-overlap"}
    else:
        from rag.embeddings import make_embedder
        from rag.rerank import CrossEncoderReranker
        emb, rr = make_embedder(cfg), CrossEncoderReranker(cfg["rerank"]["model"])
        label = {"embedder": cfg["embedding"]["model"], "reranker": cfg["rerank"]["model"]}
    res = run_benchmark(cfg, a.corpus, golden, emb, rr)
    res["meta"] = {"golden_sha": sha([a.golden]), "corpus_sha": sha(corpus_files(a.corpus)), "n": len(golden), "stack": label,
                   "src": str(root)}
    if a.out:
        Path(a.out).write_text(json.dumps(res))
    k = res["kpis"]["all"]
    print(f"recall={k['recall']:.3f} mrr={k['mrr']:.3f} ndcg={k['ndcg']:.3f} abstain_acc={k['abstain_acc']:.3f} "
          f"false_abstain={k['false_abstain']:.3f} leaks={k['leaks']} n={k['n']} stack={label['embedder']}")


if __name__ == "__main__":
    main()
