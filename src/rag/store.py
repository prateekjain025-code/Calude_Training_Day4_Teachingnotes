"""Qdrant store with named dense + sparse vectors and payload indexes."""
from datetime import datetime, timezone

from qdrant_client import QdrantClient, models as qm

from .chunking import Chunk


def make_client(cfg: dict) -> QdrantClient:
    q = cfg["qdrant"]
    return QdrantClient(url=q["url"]) if q.get("url") else QdrantClient(path=q["path"])


def ensure_collection(client: QdrantClient, name: str, dense_dim: int, recreate=False):
    if recreate and client.collection_exists(name):
        client.delete_collection(name)
    if client.collection_exists(name):
        return
    client.create_collection(
        name,
        vectors_config={"dense": qm.VectorParams(
            size=dense_dim, distance=qm.Distance.COSINE,
            hnsw_config=qm.HnswConfigDiff(m=16, ef_construct=200))},
        sparse_vectors_config={"sparse": qm.SparseVectorParams()},
    )
    for f in ("doc_id", "audience", "access_role", "status"):
        client.create_payload_index(name, f, qm.PayloadSchemaType.KEYWORD)
    client.create_payload_index(name, "effective_ts", qm.PayloadSchemaType.FLOAT)


def effective_ts(date_str: str | None) -> float:
    try:
        return datetime.fromisoformat(str(date_str)).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0


def upsert_chunks(client, name, chunks: list[Chunk], dense, sparse, batch=64):
    for i in range(0, len(chunks), batch):
        pts = []
        for c, d, (si, sv) in zip(chunks[i:i+batch], dense[i:i+batch], sparse[i:i+batch]):
            pts.append(qm.PointStruct(
                id=c.id,
                vector={"dense": d.tolist(), "sparse": qm.SparseVector(indices=si, values=sv)},
                payload={"doc_id": c.doc_id, "text": c.text, "parent_id": c.parent_id,
                         "parent_text": c.parent_text, "section_path": c.section_path,
                         "title": c.meta.get("title"), "version": c.meta.get("version"),
                         "effective_date": c.meta.get("effective_date"),
                         "effective_ts": effective_ts(c.meta.get("effective_date")),
                         "audience": c.meta.get("audience"), "access_role": c.meta.get("access_role"),
                         "status": c.meta.get("status")}))
        client.upsert(name, pts)
