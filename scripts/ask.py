import sys
sys.path.insert(0, "src")
import anthropic
from rag.config import load_config
from rag.embeddings import make_embedder
from rag.pipeline import answer
from rag.rerank import CrossEncoderReranker
from rag.store import make_client

cfg = load_config()
a = answer(make_client(cfg), make_embedder(cfg), CrossEncoderReranker(cfg["rerank"]["model"]),
           anthropic.Anthropic(), cfg, " ".join(sys.argv[1:]))
print(a.text)
if a.sources:
    print("\nSources:")
    for i, s in enumerate(a.sources, 1):
        print(f"  [{i}] {s['title']} v{s['version']} - {s['section_path']}")
