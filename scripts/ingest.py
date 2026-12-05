import sys
sys.path.insert(0, "src")
from rag.config import load_config
from rag.embeddings import make_embedder
from rag.ingest.loader import load_dir
from rag.pipeline import index_documents
from rag.store import make_client

cfg = load_config()
docs = load_dir(sys.argv[1] if len(sys.argv) > 1 else "data/raw")
n = index_documents(make_client(cfg), make_embedder(cfg), cfg, docs,
                    stats_dir=cfg["telemetry"]["path"] if cfg.get("telemetry", {}).get("enabled") else None)
print(f"Indexed {n} chunks from {len(docs)} documents")
