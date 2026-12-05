# Healthcare Support RAG: end-to-end technical architecture

Audience: healthcare administrators, clinical compliance officers, medical auditors.
Basis: repository state at release v3 (`VERSION`). Every statement is traced to a file in this repository; anything not evidenced is flagged in section 4. This document does not assert regulatory compliance (HIPAA or otherwise).

![End-to-end architecture](diagrams/architecture_e2e.png)

Vector version: [architecture_e2e.svg](diagrams/architecture_e2e.svg). Source: [architecture_e2e.mmd](diagrams/architecture_e2e.mmd).
Colour key: green = implemented; amber = decision gate; red = escalation to a human; purple = interface present, not evaluated; grey dashed = not implemented.

## 1. Layer summary

| # | Layer | Control or behaviour | Source |
|---|---|---|---|
| 1 | Ingestion | Markdown with YAML front matter; malformed `version` or `effective_date` raises an error rather than defaulting | [S1] |
| 1 | De-identification | Presidio scrubbing before indexing; raises `DeidentificationUnavailable` instead of passing raw text; regex fallback only when `allow_regex_fallback` is true (labelled DEV ONLY) | [S2] |
| 1 | Version control | Older effective versions marked superseded at index time; future-dated versions stay hidden until their date | [S3] |
| 2 | Chunking | Parent = heading section; child = 150 tokens, overlap 25; tables and fenced blocks never split | [S4][S5] |
| 2 | Embedding | BGE-M3 dense (1024) and sparse; multi-vector output switched off | [S6] |
| 2 | Index | Qdrant, named vectors `dense` and `sparse`, deterministic chunk IDs | [S7] |
| 3 | Triage | Emergency and dosing regex runs before any retrieval | [S8] |
| 3 | Retrieval | Dense and sparse branches fused by RRF inside Qdrant; filtered by caller role and document status; latest effective version per `doc_id`; parent sections returned | [S9] |
| 3 | Rerank | Cross-encoder `BAAI/bge-reranker-v2-m3` | [S10] |
| 3 | Refusal gate | Top rerank score below `rerank.min_score` (0.2) escalates instead of answering | [S11] |
| 4 | Generation | Question de-identified before the LLM call; answer must carry valid `[n]` citations; one retry, then escalation | [S12][S13] |
| 5 | Escalation | Handoff queue; the user is told a human was notified only if the handoff returned `notified=True` | [S14] |
| 5 | Telemetry | One record per query, de-identified question only | [S15] |
| 5 | Change audit | Hyperparameter changes are validated and audit-logged | [S16] |
| 6 | UI | Admin dashboard on 127.0.0.1; POST routes need an admin token and a local Origin | [S17] |
| 6 | Versions | Every release benchmarked on the same golden set, KPIs and hyperparameters | [S18] |
| 6 | Sandbox | Upload and chat tab: in-memory, no telemetry, no handoff | [S19] |

## 2. RAG options considered

| Option | Status | Evidence |
|---|---|---|
| Hybrid dense + sparse retrieval with RRF | **Implemented, selected** | [S9]; weights `dense_weight` and `sparse_weight` in [S5] |
| Hierarchical parent-child chunking | **Implemented, selected** | [S4] |
| Cross-encoder reranking | **Implemented, selected** | [S10] |
| Alternative embedders or rerankers | Interface only (`make_embedder`, `Reranker`); no alternative evaluated | [S6][S10] |
| Offline fake embedder and overlap reranker | Implemented for tests and regression only; not a proxy for production quality | [S6][S10][S20] |
| Multi-vector (ColBERT-style) retrieval | **Not implemented**; the BGE-M3 call sets `return_colbert_vecs=False` | [S6] |
| GraphRAG, agentic RAG, query rewriting or expansion | **Not implemented**; no matching code found by repository search (searched `src`, `scripts`, `eval`) | search, 2026-11-28 |
| Dense-only or sparse-only as a selectable mode | **Not implemented** as a switch | [S9] |

No comparison between these options has been run, so this document gives no evidence that the selected combination outperforms the alternatives. The only comparison on record is chunk size, measured offline (see section 4, item 3).

## 3. Source register

Paths are relative to the repository root. Line numbers refer to the state at v3.

| Ref | Source |
|---|---|
| S1 | `src/rag/ingest/loader.py:29-39` (`parse_text`, raises `ValueError` on malformed metadata); `CHANGELOG.md` v2 "Changed" |
| S2 | `src/rag/ingest/deid.py:23,51` (`DeidentificationUnavailable`, `deidentify`); `config.yaml` `privacy.*` |
| S3 | `src/rag/pipeline.py:40-58` (`mark_superseded`); `tests/test_retrieval_v2.py` (stale and future versions excluded at query time) |
| S4 | `src/rag/chunking.py:74` (`chunk_document`), `:49-50` (tables and fences kept whole) |
| S5 | `config.yaml` `chunking`, `retrieval`, `rerank` |
| S6 | `src/rag/embeddings.py:18-30` (`BGEM3Embedder`), `:56` (`make_embedder`) |
| S7 | `src/rag/store.py:14,38`; `CLAUDE.md` "Architecture" item 3 |
| S8 | `src/rag/generate.py:62` (`triage`); `src/rag/pipeline.py:119-120` |
| S9 | `src/rag/retrieve.py:9,24,34,54`; `src/rag/pipeline.py:77-94` |
| S10 | `src/rag/rerank.py:10-28`; `config.yaml` `rerank.model` |
| S11 | `config.yaml` `rerank.min_score`; `src/rag/pipeline.py:125-126`; `reports/RETRIEVAL_TRIAGE_REPORT.md` finding 1 |
| S12 | `src/rag/pipeline.py:118-137`; `config.yaml` `privacy.deidentify_for_llm` |
| S13 | `src/rag/pipeline.py:96,105` (`_citations_valid`, `_generate_grounded`) |
| S14 | `src/rag/handoff.py:3,26-37` |
| S15 | `src/rag/pipeline.py:140` (`_loggable`); `src/rag/telemetry.py:6`; `config.yaml` `telemetry` |
| S16 | `src/rag/tunables.py:72,134` (`cfg_id`, `apply_changes`) |
| S17 | `scripts/serve_dashboard.py:65,97-99,149-152` |
| S18 | `dashboard/js/tab_versions.js`; `releases/registry.json`; `scripts/benchmark_versions.py` |
| S19 | `src/rag/sandbox.py:49-66`; `CLAUDE.md` "Retrieval evaluation" |
| S20 | `eval/benchmark.py` module docstring; `CHANGELOG.md:49` |

## 4. Missing data and unverified claims

1. **Regulatory compliance is not established.** The repository does not demonstrate HIPAA or any other regulatory compliance. `CHANGELOG.md:23` states Claude API BAA and retention suitability for real PHI "is not established by this repo".
2. **De-identification is not active in this environment.** Presidio is not installed (checked by import in `.venv`, 2026-11-28; also `CHANGELOG.md:20`). The dashboard server logs that it is using the weak regex fallback, which does not remove names or most identifiers. Detection accuracy on real clinical text has not been measured.
3. **No retrieval quality figure comes from production models.** All benchmark numbers use the offline lexical stack (`CHANGELOG.md:49`, `:69`). The 150-token chunk size rests on that stack only (`reports/RETRIEVAL_TRIAGE_REPORT.md` finding 2).
4. **The refusal threshold is uncalibrated.** On the offline stack only 1 of 28 unanswerable questions abstains (`CHANGELOG.md:69`). Its behaviour with the real reranker is unmeasured.
5. **Clinical accuracy is not evaluated.** No answer-level correctness, faithfulness or clinical-safety evaluation exists; the benchmark measures retrieval only. No live Claude answers have been evaluated in the repository.
6. **Safety triage is keyword-based, not a clinical classifier** (`CHANGELOG.md:22`). Its sensitivity and specificity for emergencies are unmeasured; the golden set does not test it.
7. **Escalation has no consumer.** Nothing reads the handoff queue by default (`CHANGELOG.md:21`). No response-time commitment or owner is defined.
8. **Open defects from triage report 2** are not fixed (`CHANGELOG.md:53`): admin settings can disable safety features, re-index wipes the live collection before it succeeds, and a handoff failure can mask the emergency message.
9. **There is no end-user UI.** The only interfaces are the admin dashboard (localhost) and the sandbox chat tab. A support-agent or patient-facing interface, user authentication, and per-user role assignment are not present; the caller's role is an input to retrieval. The role-visibility rule is evidenced (`config.yaml` `access.role_visibility`), but who may claim a role is not.
10. **Dashboard figures are synthetic.** The running dashboard reports `source: sample` (synthetic telemetry from `scripts/seed_sample_data.py`). No production usage data exists.
11. **Scale is unverified.** The benchmark corpus is 18 files and about 70 chunks; embedded Qdrant is documented as dev-only (`CLAUDE.md`). Behaviour at production volume, a Qdrant server deployment, backup and retention policies are not covered.
12. **No sign-off or ownership record.** The repository records no named system owner, clinical reviewer or approval for the knowledge-base content.
