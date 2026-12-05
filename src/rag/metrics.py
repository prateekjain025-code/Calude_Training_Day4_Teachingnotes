"""Pure metric helpers (no model dependencies)."""
import math


def wer(ref: str, hyp: str) -> float:
    """Word error rate = word-level edit distance / reference length."""
    r, h = ref.lower().split(), hyp.lower().split()
    if not r:
        return 0.0 if not h else 1.0
    prev = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        cur = [i]
        for j, hw in enumerate(h, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rw != hw)))
        prev = cur
    return prev[-1] / len(r)


def precision_at_k(rels: list[int]) -> float:
    return sum(rels) / len(rels) if rels else 0.0


def ndcg_at_k(rels: list[int], n_relevant: int = 1) -> float:
    """Binary-relevance NDCG over the returned list; ideal ranking puts min(n_relevant, len) hits first."""
    dcg = sum(r / math.log2(i + 2) for i, r in enumerate(rels))
    ideal = sum(1 / math.log2(i + 2) for i in range(min(n_relevant, len(rels))))
    return dcg / ideal if ideal else 0.0


def reciprocal_rank(rels: list[int]) -> float:
    return next((1 / (i + 1) for i, r in enumerate(rels) if r), 0.0)
