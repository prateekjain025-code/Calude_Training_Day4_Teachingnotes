# Retrieval triage report
Scope: eval/golden.jsonl, eval/run_eval.py, src/rag/{retrieve,pipeline,chunking,store,rerank,embeddings,metrics}.py, config.yaml, src/rag/tunables.py, data/sample_corpus (13 docs; data/raw ignored)  ·  Date: 2026-11-28  ·  Stack used for experiments: FakeEmbedder (hashed bag-of-words, dim 64) + OverlapReranker (query-word overlap), in-memory Qdrant, copy of config with privacy.deidentify=false, deidentify_for_llm=false, telemetry disabled. No file other than this report was written.

## Verdict
The golden set (3 questions) cannot support any tuning decision. With n=3 even a perfect recall of 1.0 has a 95% Wilson interval of 0.44 to 1.00, and the set touches 3 of 47 sections and 2 of 13 documents. Nothing in it exercises the role filter for clinical_staff, versioning, numeric tables beyond one cell, paraphrase, hard negatives or abstention. On this corpus the chunking, HNSW and RRF parameters are provably inert (every section is at most 55 whitespace tokens, 47 chunks total), so the quality limits are the evaluation set, the lack of an abstention measurement, and the untested real reranker/threshold. First: grow and stratify the golden set (about 150 questions, with a dev/test split, all roles and unanswerable items), then calibrate `rerank.min_score` on the real reranker. Do not sweep chunk size, HNSW ef or RRF k yet.

## Corpus and golden-set facts
| Item | Value |
|---|---|
| Documents / files | 13 files, 12 doc_ids (appointments_policy has v1 superseded and v2 current) |
| Sections / chunks indexed | 47 / 47 (one chunk per section at every chunk size from 100 to 800 tokens; 48 at size 50) |
| Section length, whitespace tokens (min / median / max) | 11 / 28 / 55; 0 of 47 sections exceed 100 tokens |
| Roles in corpus | support_agent 11 files, clinical_staff 2 files (clinician_triage_protocol, escalation_runbook); no "public" docs |
| Golden n | 3 (no dev/test split) |
| Categories | exact/near-lexical lookup 2 (cancel window, no-show fee); low-overlap paraphrase 1 (appeal window); numeric/table 1 (overlaps the lookups); hard negative 0; version-sensitive 0 (the cancel question has a v1/v2 conflict, 48 vs 24 hours, but is not labeled or checked as such); role-restricted 0; unanswerable 0 |
| Coverage | 3 of 47 sections (6%), 2 of 13 files (15%); clinical_staff docs 0%; v1 doc 0% |
| Label validity | 3 of 3 valid: expected doc exists, text occurs in the current-version section, retrievable under support_agent |
| Question/answer-section token overlap (fraction of question tokens in section) | 0.50, 0.00, 0.57 |
| 95% interval width at observed recall | recall 1.0, n=3: 0.44 to 1.00 (width 0.56). For recall 0.8: n=50 gives 0.67 to 0.89; n=200 gives 0.74 to 0.85 |

Baseline on the golden set (offline stack, defaults): recall@6=1.00, precision@6=0.17, MRR=0.56, NDCG@6=0.66, n=3. Do not treat these as real numbers for the production stack.

## Findings (ranked by expected impact on retrieval quality)

### [High] Golden set is too small, too narrow and has no split  ·  Confirmed
- **Evidence:** eval/golden.jsonl has 3 lines (all support_agent, all in 2 documents). Coverage 3/47 sections. Wilson interval for 3/3 is 0.44 to 1.00. Dropping `top_k_final` from 6 to 3 moves recall from 1.00 to 0.67, one question, which is indistinguishable from noise at this n.
- **Why it matters:** Any hyperparameter change will look like a win or a loss based on a single question. Overfitting the set is trivial, and the 11 other support documents, both clinician documents and the version logic are untested.
- **Recommendation:** Expand to roughly 150 to 200 questions: at least 3 questions per section for the 15 to 20 most-used sections plus at least 1 per section elsewhere; categories in the evaluation plan below. Split into dev (about 60%) and a frozen test set (about 40%). Use a label format that allows several acceptable passages, for example `expect: [{doc_id, section_path, text}]`.
- **How to verify:** Report a bootstrap or Wilson interval with every run. At n=150 and recall near 0.8 the interval is about +/-0.06, so only differences larger than about 0.08 to 0.10 (paired comparisons are more sensitive) should be acted on.

### [High] No abstention or role-restriction evaluation; the rerank threshold is uncalibrated  ·  Confirmed (offline) / Needs check (real stack)
- **Evidence:** eval/run_eval.py:22-30 scores only answerable questions and always calls `retrieve_context` with the default role (support_agent). `rerank.min_score: 0.2` (config.yaml) is applied at src/rag/pipeline.py:~97 against sigmoid scores from CrossEncoderReranker (src/rag/rerank.py:17-20). Offline probes with the OverlapReranker: out-of-scope questions ("What is the PTO policy for employees?", "What is the capital of France?") got top scores 0.57 and 0.50, above the 0.2 gate, because stopwords match; only 1 of 9 probes scored 0.2. So the gate would almost never fire on that scorer.
- **Why it matters:** The offline scores say nothing about BGE-reranker, but they show the gate is only meaningful for the scorer that produced the scores, and nothing in the repo measures false-answer or false-escalation rates. 0.2 on a sigmoid cross-encoder is a plausible but unvalidated value.
- **Recommendation:** Add 30 to 40 unanswerable questions (out-of-scope, near-domain but absent, wrong-role) and report, per `min_score` in 0.05 steps on the real reranker, the abstention rate on unanswerable questions versus the false-escalation rate on answerable ones. Pick the threshold at the target operating point (for a healthcare setting, favor escalating over answering wrongly). Add a clinical_staff slice to the eval and a `role` field per question.
- **How to verify:** ROC or precision-recall of top rerank score for answerable vs unanswerable on the dev set; confirm on the test set.

### [Medium] Single-doc, single-text labels and a precision metric that is capped  ·  Confirmed
- **Evidence:** Relevance is `doc_id == expect_doc and expect_text in parent_text` (run_eval.py:25). One relevant parent per question, so precision@6 cannot exceed 1/6=0.167, which is exactly the value observed. Substring matching also accepts `$100` inside `$1000`, and `24 hours` could match any other "24 hours" in the same document. NDCG uses n_relevant=1 (metrics.py:14), and there is no per-question output or failure listing.
- **Why it matters:** Precision@k is uninformative and will always decrease as `top_k_final` rises; MRR/NDCG are the usable metrics. Multi-section facts or two documents that both answer a question are mislabeled as misses.
- **Recommendation:** Report recall@k, MRR and NDCG (with graded or multi-label relevance), and drop precision@k from decisions. Match on `section_path` as well as text, and print per-question misses.
- **How to verify:** Re-run after relabeling; precision should then be reported against the true number of relevant passages.

### [Medium] Role filter makes the two corpora fully disjoint; clinical_staff is untested  ·  Confirmed
- **Evidence:** `build_filter` (retrieve.py:9-17) matches `access_role in [role, "public"]`. No corpus file is "public". Running the 3 golden questions as clinical_staff gives recall 0.00 (only clinician_triage_protocol and escalation_runbook are returned), and support_agent never sees the clinician docs (e.g. "What is the nurse line extension?" returns claims_faq and visitor info for support_agent, and the runbook and triage protocol for clinical_staff). clinical_staff cannot see any patient-facing policy, so a clinician asking the cancellation question gets only irrelevant clinician chunks, with no way to notice other than the gate.
- **Why it matters:** This is either intentional (strict separation, which then needs tests that no leakage occurs in either direction) or a gap (clinicians probably should see patient docs). Either way the golden set does not check it. The retrieval still returns 6 chunks of unrelated material for the wrong role, so the min_score gate is the only safeguard.
- **Recommendation:** Decide the policy. If clinical_staff should read patient documents, include `support_agent`/`public` in its allowed set (for example a role hierarchy map) or tag shared docs "public". Add golden questions with `role` and `must_not_retrieve` for restricted documents.
- **How to verify:** Leakage count (restricted chunks returned to the wrong role) must be 0; recall by role.

### [Medium] Rerank/cut happens at chunk level, parent de-duplication after the cut; shared parent_id across versions  ·  Likely
- **Evidence:** `retrieve_context` reranks and keeps `top_k_final` chunks (pipeline.py:~85), and `expand_to_parents` de-duplicates afterwards (retrieve.py:49-56). On this corpus it is harmless because chunks equal sections (47 chunks, 47 sections). `parent_id` is a uuid5 of `doc_id|path` without version (chunking.py:~85), so v1 and v2 "Cancellations" share a parent_id (46 unique parents for 47 sections). Superseded v1 is filtered by status, so no collision occurs today (0 v1 hits across the golden questions).
- **Why it matters:** With real long sections, several chunks of one section can fill `top_k_final` and collapse to 1 to 2 distinct contexts, shrinking what the LLM sees. The version-less parent_id would merge versions if a status filter or re-ingest ever lets two versions coexist (for example a future-dated v3).
- **Recommendation:** De-duplicate by parent before taking top_k_final (or retrieve more and cut after expansion); include version in parent_id.
- **How to verify:** Add long-section documents and a test asserting `top_k_final` distinct parents are returned.

### [Low] Query handling is absent (no abbreviation, synonym, number or unit normalization)  ·  Likely
- **Evidence:** hybrid_search embeds the raw question (retrieve.py:32). Offline paraphrase probes ("How many hours before my visit may I call off?", "What does a missed visit cost for a specialist?") ranked telehealth_guide first, not the appointments policy. That reflects the weak FakeEmbedder/OverlapReranker, not BGE-M3, so it is not evidence about production.
- **Why it matters:** Real paraphrases are the most likely production failure, and the golden set has only one low-overlap question.
- **Recommendation:** Add 20 or more paraphrase questions first; only add query rewriting or a synonym map if the real stack misses them.
- **How to verify:** Recall on the paraphrase slice with the real embedder; effect needs about 10 points to exceed noise at n=30.

### [Low] Minor engineering notes  ·  Likely
- `retrieve_context.last` is a function attribute used to pass timings (pipeline.py), not safe under concurrent requests.
- `run_eval.py` needs the real BGE-M3 and cross-encoder and appends telemetry; it cannot run offline, so CI has no retrieval regression gate.
- The tunables help text says top_k_retrieve is pulled from EACH of dense and sparse; the final fused `limit` is also `top_k` (retrieve.py:43), so the fused list is truncated to the same number.
- `top_k_final <= top_k_retrieve` is validated (tunables.py), but `child_tokens` has min 100 while sections here are at most 55 tokens.

## Hyperparameter table
| Parameter | Current | Detectable on this corpus/golden set? | Recommendation |
|---|---|---|---|
| chunking.child_tokens | 400 | No. Max section is 55 tokens; chunk count is 47 for sizes 100 to 800 and metrics are identical (measured) | Leave. Revisit when real documents have sections above about 300 tokens; sweep 200/300/400/600 then |
| chunking.overlap_tokens | 50 | No (same reason: no section is split) | Leave |
| retrieval.top_k_retrieve | 50 | Weakly. Corpus has 47 chunks (after role filter 33 for support_agent), so 50 returns every chunk and is a no-op as a pool limit. Offline: pools of 5 and 10 lost recall (0.67), 20 and above equal 1.00 (n=3, noise) | Keep 50; it only matters once the corpus is above about 500 chunks |
| retrieval.top_k_final | 6 | Partly. Offline recall 0.33/0.67/0.67/1.00/1.00 for 1/2/3/6/10 (n=3, not significant) | Keep 6 until a larger set shows the recall-vs-token cost curve; one relevant parent per question suggests 4 to 6 is enough, but verify on multi-section questions |
| retrieval.rrf_k | 60 | No. Metrics identical for k=1, 10, 60, 200 (measured). There is no dense/sparse weighting parameter, so relative strength cannot be tuned | Leave. If real embeddings show one branch dominating, consider weighted RRF |
| retrieval.hnsw_ef | 128 | No. At 47 vectors HNSW search is effectively exhaustive; ef 16/128/512 gave identical results | Leave; dead at this scale |
| rerank.min_score | 0.2 | Not offline. Overlap scores (0.0 to 0.57) are not comparable to the cross-encoder's sigmoid; out-of-scope questions scored 0.50 to 0.57 offline | Calibrate on the real reranker with an unanswerable set (finding 2) |
| embedding.* / rerank.model | BGE-M3 / bge-reranker-v2-m3 | No (not run here) | Compare against the baseline on the expanded set |
| privacy.deidentify | true | Not tested (disabled in experiments); scrubbing may alter numbers or dates inside chunks | Run the eval once with it on and compare |
| Hard-coded: HNSW m=16, ef_construct=200 (store.py), prefetch limit = top_k, no audience filter in eval | fixed | No | Leave; expose only if corpus grows |

## What not to tune (yet)
- `chunking.child_tokens` and `overlap_tokens`: all 47 sections are shorter than any permitted chunk size (min 100), so chunking is a no-op here.
- `hnsw_ef`: 47 vectors, results identical across 16 to 512.
- `rrf_k`: identical metrics from 1 to 200 on this set; with a pool covering the whole corpus, the order is dominated by the reranker anyway.
- `top_k_retrieve` above 50: equal to or larger than the number of chunks.

## Proposed evaluation plan
- **Size and splits:** about 150 to 200 questions; dev 60% / frozen test 40%, stratified by category and role. Change hyperparameters on dev only; touch test once per decision.
- **Categories (target counts):** exact lookup 30; paraphrase/synonym with token overlap below 0.3 about 30; numeric/table 20; hard negatives (similar facts in different documents, e.g. cancellation vs late-fee vs refund) 20; version-sensitive (v1 vs v2 appointments: the answer must be 24 hours/$25, never 48 hours/$10) 10; role-restricted (clinical_staff vs support_agent, both directions) 20; unanswerable 30 to 40; multi-section 10.
- **Coverage:** at least one question for every section (47) and every document, both roles.
- **Label format:** `{q, role, audience, answerable, expect: [{doc_id, version, section_path, text}], must_not: [...]}`; relevance by section, graded if several passages answer.
- **Metrics:** recall@k, MRR, NDCG@k on answerable questions; abstention precision/recall on unanswerable; leakage count; per-question diffs; bootstrap intervals; drop precision@k.
- **Sweep design:** one parameter at a time on the real stack (top_k_final 3/4/6/8, min_score 0.1 to 0.5, then chunking once real long documents exist), paired comparison against the baseline, and pick the setting by MRR/NDCG plus abstention F1, with token cost as a tiebreak. Keep a leakage check (token overlap with the labeled passage) when writing questions, and reserve a hold-out the tuners never see.
- **Regression gate:** an offline subset using FakeEmbedder/OverlapReranker for filter, version and role invariants in CI (those transfer), separate from the real-stack quality eval.

## Not checked
- BGE-M3 and bge-reranker-v2-m3 behavior (not run; no downloads or external calls). The offline stack's absolute numbers, the abstention scores and the paraphrase failures do not transfer. What does transfer: pipeline logic (filters, role isolation, version supersession with 0 v1 hits, parent expansion, chunk counts, section lengths) and the "parameter is inert at this scale" conclusions for chunking, HNSW and RRF.
- Real token counts (the chunker uses whitespace tokens, so real model tokens will be higher), LLM generation/faithfulness, the Presidio de-identification effect, audience filtering, effective-date filtering against future-dated documents, and production query traffic.
- data/raw and other files under reports/ were not read.
