"""Embedder interface: dense + sparse. BGE-M3 (local) is default; FakeEmbedder for tests."""
import hashlib
import re
from abc import ABC, abstractmethod

import numpy as np

Sparse = tuple[list[int], list[float]]


class Embedder(ABC):
    dense_dim: int

    @abstractmethod
    def embed(self, texts: list[str]) -> tuple[np.ndarray, list[Sparse]]: ...


class BGEM3Embedder(Embedder):
    def __init__(self, model="BAAI/bge-m3", dense_dim=1024):
        from FlagEmbedding import BGEM3FlagModel
        self.m = BGEM3FlagModel(model, use_fp16=False)
        self.dense_dim = dense_dim

    def embed(self, texts):
        o = self.m.encode(texts, return_dense=True, return_sparse=True, return_colbert_vecs=False)
        sparse = []
        for w in o["lexical_weights"]:
            ids = [int(k) for k in w]
            sparse.append((ids, [float(w[k]) for k in w]) if ids else ([0], [0.0]))
        return np.asarray(o["dense_vecs"], dtype=np.float32), sparse


class FakeEmbedder(Embedder):
    """Deterministic hashed bag-of-words; lets tests run with no model download."""
    def __init__(self, dense_dim=64):
        self.dense_dim = dense_dim

    def _tok(self, t):
        return re.findall(r"[a-z0-9]+", t.lower())

    def embed(self, texts):
        dense, sparse = [], []
        for t in texts:
            v = np.zeros(self.dense_dim, dtype=np.float32)
            counts: dict[int, float] = {}
            for w in self._tok(t):
                h = int(hashlib.md5(w.encode()).hexdigest(), 16)
                v[h % self.dense_dim] += 1.0
                counts[h % 100_000] = counts.get(h % 100_000, 0) + 1.0
            n = np.linalg.norm(v)
            dense.append(v / n if n else v)
            sparse.append((list(counts), list(counts.values())) if counts else ([0], [0.0]))
        return np.stack(dense), sparse


def make_embedder(cfg: dict) -> Embedder:
    e = cfg["embedding"]
    if e["backend"] == "fake":
        return FakeEmbedder()
    return BGEM3Embedder(e["model"], e["dense_dim"])
