# Stack comparison: top 3 combinations

Scores are 1-5 (5 = best) and are design judgments, **not benchmark results**. Validate with `eval/run_eval.py` on a real golden set.

## 1. The 6 steps per combination

| Step | A: Self-hosted (**implemented**) | B: Managed | C: Minimal infra |
|---|---|---|---|
| 1. Data format | Markdown + YAML metadata, PHI de-identified | Same as A | Same as A |
| 2. Chunking | Hierarchical (~400-token child, section parent, tables atomic) | Same as A | Fixed ~400 tokens with heading prefix |
| 3. Tokenization | BGE-M3 tokenizer (dense + learned sparse) | Voyage tokenizer + BM25 analyzer | Postgres FTS + model tokenizer |
| 4. Embedding | BGE-M3 (local) | voyage-3-large (hosted) | bge-small / e5-base (local) |
| 5. Indexing | HNSW + sparse inverted, RRF fusion, cross-encoder rerank | HNSW + BM25, RRF fusion, rerank API | pgvector HNSW + GIN full-text, RRF in SQL |
| 6. Vector DB | Qdrant (self-hosted) | Qdrant Cloud / Weaviate Cloud | Postgres + pgvector |
| **Best for** | **Production with PHI in-house (recommended)** | Fast start, BAAs signed | Prototype, under ~1M chunks |

## 2. Scores

| Criterion | A | B | C |
|---|---|---|---|
| Retrieval quality | 5 | 5 | 3 |
| PHI privacy | 5 | 2 | 5 |
| Setup speed | 3 | 5 | 4 |
| Low ops burden | 3 | 5 | 5 |
| Latency | 3 | 4 | 5 |
| Low cost | 3 | 2 | 5 |
| Scale ceiling | 5 | 5 | 2 |
| **Total (of 35)** | **27** | **28** | **29** |
| **Total, privacy weighted x2 (of 40)** | **32** | **30** | **34** |

The unweighted totals are close, so the raw sum alone doesn't separate them. C wins both totals, but its quality (3) and scale (2) scores are the ones that matter for production healthcare support. That is why the verdict below doesn't follow the total.

## 3. Verdict

| Situation | Pick | Why |
|---|---|---|
| Production, PHI must stay in your environment | **A (recommended)** | Top quality and top privacy, scales well |
| Small team, can sign BAAs, ship fast | B | Lowest ops, quickest start |
| Prototype or corpus under ~1M chunks | C | Cheapest and simplest, one database |

## 4. Recommended combination

| Step | Choice |
|---|---|
| 1. Data format | Markdown + YAML metadata, Presidio de-identification |
| 2. Chunking | Hierarchical, ~400-token children, section parents |
| 3. Tokenization | BGE-M3 tokenizer |
| 4. Embedding | BGE-M3 (dense + sparse) |
| 5. Indexing | HNSW + sparse, RRF, `bge-reranker-v2-m3` |
| 6. Vector DB | Qdrant (self-hosted) |

Migrating from C to A only requires swapping `store.py` and `embeddings.py`.

Note on PHI: embeddings, the vector DB and reranking stay in your environment in combination A, but the answer step does not. The retrieved passages and the de-identified question are sent to the Claude API in every combination. Before using real patient data, confirm your Anthropic agreement (BAA / data-retention terms) covers it. This repo does not establish that. The question is de-identified (Presidio) before it is sent, and the pipeline refuses to run if Presidio is unavailable.
