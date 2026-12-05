"""Cross-encoder reranking."""
from abc import ABC, abstractmethod


class Reranker(ABC):
    @abstractmethod
    def score(self, query: str, texts: list[str]) -> list[float]: ...


class CrossEncoderReranker(Reranker):
    def __init__(self, model="BAAI/bge-reranker-v2-m3"):
        from sentence_transformers import CrossEncoder
        self.m = CrossEncoder(model)

    def score(self, query, texts):
        import numpy as np
        s = self.m.predict([(query, t) for t in texts])
        return (1 / (1 + np.exp(-s))).tolist()   # sigmoid -> 0..1


class OverlapReranker(Reranker):
    """Cheap lexical fallback for tests."""
    def score(self, query, texts):
        q = set(query.lower().split())
        return [len(q & set(t.lower().split())) / max(len(q), 1) for t in texts]


def rerank(reranker: Reranker, query: str, hits: list[dict], top_k: int) -> list[dict]:
    if not hits:
        return []
    scores = reranker.score(query, [h["text"] for h in hits])
    for h, s in zip(hits, scores):
        h["rerank"] = s
    return sorted(hits, key=lambda h: h["rerank"], reverse=True)[:top_k]
