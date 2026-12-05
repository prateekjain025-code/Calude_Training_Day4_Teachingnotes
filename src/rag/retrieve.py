"""Hybrid retrieval: dense + sparse prefetch fused with RRF inside Qdrant, with access/version filters."""
from collections import defaultdict
import time
from datetime import date

from qdrant_client import models as qm


def build_filter(role: str, audience: list[str] | None = None, now_ts: float | None = None,
                 visibility: dict | None = None) -> qm.Filter:
    """visibility maps a caller role to the document access_role values it may read (config access.role_visibility);
    an unknown role sees only its own documents plus 'public'."""
    allowed = (visibility or {}).get(role, [role, "public"])
    must = [
        qm.FieldCondition(key="effective_ts", range=qm.Range(lte=now_ts if now_ts is not None else time.time())),
        qm.FieldCondition(key="access_role", match=qm.MatchAny(any=list(allowed))),
        qm.FieldCondition(key="status", match=qm.MatchValue(value="active")),
    ]
    if audience:
        must.append(qm.FieldCondition(key="audience", match=qm.MatchAny(any=audience)))
    return qm.Filter(must=must)


def keep_latest_effective(hits: list[dict], today: str | None = None) -> list[dict]:
    """Drop future-dated docs and superseded versions of the same doc_id."""
    today = today or date.today().isoformat()
    best: dict[str, int] = defaultdict(int)
    ok = [h for h in hits if (h["effective_date"] or "") <= today]
    for h in ok:
        best[h["doc_id"]] = max(best[h["doc_id"]], int(h["version"] or 0))
    return [h for h in ok if int(h["version"] or 0) == best[h["doc_id"]]]


def hybrid_search(client, collection, embedder, query: str, role: str, audience=None, top_k=50,
                  rrf_k: int = 60, hnsw_ef: int = 128, dense_weight: float = 1.0, sparse_weight: float = 1.0,
                  visibility: dict | None = None) -> list[dict]:
    dense, sparse = embedder.embed([query])
    flt = build_filter(role, audience, visibility=visibility)
    si, sv = sparse[0]
    res = client.query_points(
        collection,
        prefetch=[
            qm.Prefetch(query=dense[0].tolist(), using="dense", limit=top_k, filter=flt,
                        params=qm.SearchParams(hnsw_ef=hnsw_ef)),
            qm.Prefetch(query=qm.SparseVector(indices=si, values=sv), using="sparse", limit=top_k, filter=flt),
        ],
        query=qm.RrfQuery(rrf=qm.Rrf(k=rrf_k, weights=[dense_weight, sparse_weight])),   # order = prefetch order
        limit=top_k, with_payload=True,
    )
    hits = [{**p.payload, "id": str(p.id), "rrf": p.score} for p in res.points]
    return keep_latest_effective(hits)


def expand_to_parents(hits: list[dict]) -> list[dict]:
    seen, out = set(), []
    for h in hits:
        if h["parent_id"] in seen:
            continue
        seen.add(h["parent_id"])
        out.append({**h, "context": h["parent_text"]})
    return out
