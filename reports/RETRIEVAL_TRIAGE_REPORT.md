# Retrieval triage report
Scope: eval/golden.jsonl, config.yaml, src/rag/{tunables,retrieve,pipeline,chunking,rerank,store}.py, eval/{benchmark,sweep}.py, eval/sweep_results.json, releases/registry.json, METRICS.md, data/sample_corpus  ·  Date: 2026-11-28  ·  Stack used for experiments: FakeEmbedder (hashed bag-of-words, 64-d) + OverlapReranker, in-memory Qdrant, config defaults (overrides=False, v2: chunk 150/25). Nothing was run against BGE-M3 or bge-reranker-v2-m3.
This overwrites the earlier file at this path (the only permitted output location). Source and data were not modified.

## Verdict
The golden set is clean (0 invalid labels from `--validate`, 98% section coverage, 8 categories) but too small and too easy in places to support fine-grained tuning. n=101 answerable questions gives a Wilson interval about 15 points wide, and the corpus is so small (56 active sections, 64 chunks) that most of the retrieval tunables cannot show an effect. The biggest limits are: (1) every tuning result so far comes from the offline word-overlap stack, including the v2 chunk-size change, so it does not show anything about production quality; (2) abstention (`rerank.min_score`) cannot be set from this data, because the only score distributions available come from the wrong reranker; (3) the corpus has only two long documents, so chunking, `top_k_retrieve` and `hnsw_ef` are barely testable. Do first: run `eval/sweep.py --stack real` and `eval/benchmark.py --stack real` to get real-stack baselines, then calibrate `rerank.min_score` on those scores, then grow the golden set and corpus (plan below).

## Corpus and golden-set facts
| Item | Value |
|---|---|
| Documents / files | 15 files, 14 doc_ids (appointments_policy has v1 and v2; v1 is marked `superseded` at index time, so only v2 is searchable) |
| Active sections (parents) | 56 |
| Chunks indexed | 64 at 150/25 (v2 default); 56 at 400/50; 75 at 100/25 |
| Section length, whitespace tokens (min / median / max) | 22 / 43 / 274 |
| Sections longer than 150 tokens | 9, all in billing_disputes and patient_rights; 10 above 100; none above 400 |
| Golden n | 129 (dev 81, test 48; dev/test split exists and the sweep respects it) |
| Answerable / unanswerable (no `expect`) | 101 / 28 (24 labeled `unanswerable` plus 4 `role` questions with no expected passage) |
| Categories | lookup 35, unanswerable 24, paraphrase 20, numeric 14, hard_negative 14, role 12, multi_section 6, version 4 |
| Roles | support_agent 121, clinical_staff 8 |
| Expected passages per question | 0: 28, 1: 91, 2: 8, 3: 2 |
| Section coverage | 53 of 56 (95%) of active sections are a target. Uncovered: one section each in insurance_coverage_guide, prescriptions_refills, telehealth_guide. Every document has at least one question. |
| Valid labels | 100% (`benchmark.py --validate`: problems = []) |
| Mean question/section token overlap (stopwords removed) | lookup 0.77, numeric 0.84, role 0.81, version 0.70, hard_negative 0.53, multi_section 0.35, paraphrase 0.22 |
| 95% Wilson interval, recall 0.8 | n=101: 0.71-0.87 (width 15 pts); dev n=63: 0.69-0.88 (19 pts); test n=38: 0.65-0.90 (25 pts) |
| Offline baseline (v2 config, all 129) | recall 0.693, MRR 0.518, NDCG 0.539, precision@6 0.120, abstain_acc 0.036, false_abstain 0.0, leaks 0 |

## Findings (ranked by expected impact on retrieval quality)

### [High] Abstention threshold cannot be calibrated and does almost nothing on the offline stack  ·  Confirmed (offline) / Needs check (real)
- **Evidence:** `rerank.min_score: 0.2` (config.yaml). With OverlapReranker the best score for answerable questions has mean 0.51 (min 0.22, max 0.90) and for unanswerable ones mean 0.45 (min 0.14, max 0.71): the two distributions overlap almost completely (for example, "What is the capital of France?" scores 0.67). At 0.2, abstention accuracy is 4% (1 of 28); at 0.4, 25% of unanswerable are caught but 20% of answerable are falsely refused; at 0.5, 57% caught and 44% falsely refused. Registry shows abstain_acc 0.0 for v1. Sweep pick of 0.3 had a utility interval [-0.010, +0.062], so it is not significant.
- **Why it matters:** The 28 unanswerable questions are 22% of the set, but the system as measured never abstains on them. In production this is the main safety valve against answering from an irrelevant section. A cross-encoder sigmoid score has a very different scale than word-overlap fraction, so 0.2 is a placeholder.
- **Recommendation:** `rerank.min_score`: do not change from the offline numbers. Run `.venv/bin/python eval/benchmark.py --stack real --out /tmp/real.json` (writes outside the repo; do not commit), plot best_score for answerable vs unanswerable, and choose the threshold at the target false-abstain rate (suggested: at most 5% on dev answerable). Expect the real reranker to separate them far better. Also consider a margin rule (top1 minus top2) and a hard-negative-aware abstention test.
- **How to verify:** abstain_acc and false_abstain on the dev split only, then once on test. With 18 dev unanswerable questions, abstain_acc has a +/-0.2 interval, so only a jump of more than 20 points is distinguishable. Add unanswerable questions first (see plan).

### [High] The v2 chunk-size change (400 to 150) is supported only by the offline word-overlap scorer  ·  Likely
- **Evidence:** eval/sweep_results.json: stack "offline"; [150,25] dev utility +0.052, interval [+0.023, +0.092]; [100,0] and [100,25] gave +0.057. No section is longer than 400 tokens, so 400/50 is identical to whole-section chunks (56 chunks = 56 sections) and 300 and 600 are identical to 400 (all 0.356 in the sweep). Only 9 sections (all in billing_disputes and patient_rights, which also appear as the wrong top hits for many paraphrase misses, e.g. g036, g041, g044, g045, g047) can be split at 150. Re-running here: chunk 100/150/400 gives recall 0.743/0.693/0.663 on the full set.
- **Why it matters:** OverlapReranker counts unique shared words between the query and the chunk text; long sections collect more incidental matches (a hub effect), so splitting them helps this scorer. A real cross-encoder reads the chunk in context and is not affected the same way. Also, the label is matched on `parent_text` (retrieve/benchmark `_matches`), so chunk size changes only which chunk scores, not what the answer context is. I did not isolate the mechanism with an ablation, so this is inference from the code.
- **Recommendation:** Keep `chunking.child_tokens: 150` / `overlap_tokens: 25` only as a provisional value (it costs 12% more vectors, about 8 extra, and cannot hurt retrieval of short sections). Re-run `eval/sweep.py --stack real`; adopt 150 only if the real-stack interval is above zero. Do not tune chunking further until the corpus has long documents (see next point).
- **How to verify:** Paired bootstrap on dev utility with the real stack, using the existing `compare()`. The smallest detectable change at n=81 is about 0.02-0.03 utility given the intervals in sweep_results.json.

### [High] Corpus is too small and too short to exercise most hyperparameters  ·  Confirmed
- **Evidence:** 64 chunks; `top_k_retrieve: 50` per branch means up to 64 of 64 chunks are candidates. Sweep: top_k_retrieve 30, 50 and 100 give identical results (0.603 recall, all deltas 0.000); my run: 20 and 64 are identical (0.693). Values 5 and 10 are lower only because they are smaller than top_k_final's useful range. `hnsw_ef` 16, 128 and 512 gave identical recall and utility (0.693 / 0.4218). Embedded Qdrant (store.py note in CLAUDE.md) does not use payload indexes and 64 vectors do not need HNSW.
- **Why it matters:** Any "tuning" of these values on this corpus is noise or a no-op, and any apparent effect cannot be expected to transfer to a real knowledge base of thousands of chunks.
- **Recommendation:** Add a realistic-size benchmark corpus (at least 300 sections, with 20+ sections above 300 tokens and several tables) before touching top_k_retrieve, hnsw_ef or chunking again. For now leave `top_k_retrieve: 50` and `hnsw_ef: 128`. For production-sized indexes, target top_k_retrieve of roughly 5-10 times top_k_final (50 is reasonable); sweep 20/50/100 on the larger corpus.
- **How to verify:** recall@top_k_final and p95 latency at corpus size >= 5,000 chunks, against a Qdrant server (payload indexes active).

### [Medium] top_k_final is a token-cost/recall trade-off and the metrics reward more context  ·  Confirmed
- **Evidence:** 91 of 101 answerable questions have one expected passage; only 10 have 2-3. Recall rises 0.436 (k=1), 0.574 (3), 0.693 (6), 0.802 (10) while precision@k falls 0.436, 0.195, 0.120, 0.084. Precision@k is capped at 1/k for the 91 single-passage questions, so it should not be used for selection. The sweep correctly refuses to auto-adopt it, but its "pick" of 10 is just the largest value.
- **Why it matters:** Each extra section sent to Claude is a full `parent_text` (median 43 tokens, up to 274 whitespace tokens, so perhaps 400 tokens). k=6 to 10 adds roughly 1.5-2.5k input tokens per answer on the long docs, and also raises the chance of distracting context. Recall at 10 vs 6 (+0.11) is the only thing measured; answer correctness at these k is not measured.
- **Recommendation:** Keep `retrieval.top_k_final: 6`. Decide using end-to-end answer correctness (LLM-graded or human) on the real stack, plus recall@3 / recall@6 / recall@10 reported together. Consider a score-gap cutoff instead of a fixed k.
- **How to verify:** Answer-level correctness and input_tokens (already in telemetry); no retrieval-only metric answers this.

### [Medium] Hard categories show a lexical/semantic gap that the offline stack cannot assess  ·  Confirmed (offline numbers) / Needs check (real)
- **Evidence:** Offline recall by category: lookup 0.91, hard_negative 0.64, role 0.75, multi_section 0.83 (n=6), paraphrase 0.55, numeric 0.43, version 0.25 (n=4). Question/section overlap is 0.22 for paraphrase vs 0.77 for lookup, 0.84 for numeric. Probe queries I wrote with abbreviations or synonyms ("what's the copay for ER?", "how many biz days for an EOB", "chart sent to another hospital") rank the correct section only for the direct word match; the abbreviation and synonym ones return irrelevant patient_rights / billing_disputes sections.
- **Why it matters:** With hashed bag-of-words there is no semantics, so paraphrase and numeric failures are expected. BGE-M3 will handle part of this; the numeric failures (14 questions) may persist because dense models handle exact figures and units poorly, and the sparse branch tokenisation of "$25" / "24 hours" is untested.
- **Recommendation:** After running the real stack, look at the per-category table first. If numeric recall is still low, set `retrieval.sparse_weight` to 1.5-2.0 (config.yaml; already wired to Qdrant RRF weights). If paraphrase is low, set `retrieval.dense_weight` higher. Consider a small query-normalisation step (abbreviation glossary: EOB, ER, PCP, HSA) in `retrieve.hybrid_search` before embedding. Weights in the offline sweep (best 1.0/0.0 at +0.014, interval [-0.002, +0.034]) are not significant and depend on the scorer; ignore them.
- **How to verify:** per-category recall on the real stack; with n=14 numeric and n=20 paraphrase, only differences above about 20 points are distinguishable, so add questions first.

### [Medium] Version-sensitive tests do not test the version logic  ·  Confirmed
- **Evidence:** Only 4 version questions (g090-g093), all on one document pair (appointments_policy v1/v2). v1 is marked `superseded` by `mark_superseded` at index time, so it is not in the index and `must_not` can never be violated (leaks = 0 for every run, registry too). Offline recall is 0.25 because "late cancellation fee" does not match "late-cancellation" and the paraphrase g092 ("$10") is a stale-number trap with no scorer-independent signal. The query-time `keep_latest_effective` path (only reached if the index contains several active versions, e.g. a future-dated v3 or re-ingest without `mark_superseded`) is not covered by the golden set.
- **Why it matters:** The zero-leak figure gives false assurance. The risk is a stale version retrieved after ingestion bypasses `mark_superseded` (for example, a version whose effective date passes after the last ingest; the docstring says re-ingest is needed).
- **Recommendation:** Add a second corpus pair with a future-dated v3 (effective after today) and one document where both versions share a heading; add 10-15 version questions (stale numbers, "as of" dates). Add a test that indexes without `mark_superseded` and runs the same questions. Consider doing the status check at query time against `effective_ts` (already in the filter), which is robust to date passing.
- **How to verify:** leaks = 0 and recall on version questions >= the non-version baseline, on both indexing paths.

### [Medium] Hard negatives and role restrictions are under-sampled  ·  Confirmed
- **Evidence:** hard_negative n=14, role n=12 (8 support_agent asking about clinician documents, 4 clinical_staff), clinical_staff is only 8 of 129 questions, multi_section n=6, multi-passage labels in 10 questions. Single-label limitation: 91 questions list one passage even where related sections exist (e.g. g003 lists two correct documents but others like refunds and late fees may also answer); recall counts a miss if a legitimate alternative is returned.
- **Why it matters:** Wrong-document hits on lookalike policies are the likely production failure, and there are too few cases to detect a regression.
- **Recommendation:** Grow to at least 30 questions each for hard_negative, role (with both roles and both audiences) and multi_section; add an `alt_expect` field (any-of) for questions with several valid answers.
- **How to verify:** Leak count (must_not) and recall per category.

### [Low] Leakage / inflation of lexical categories  ·  Confirmed
- **Evidence:** Mean token overlap between question and labeled section is 0.77 (lookup), 0.84 (numeric), 0.81 (role), 0.70 (version). Offline lookup recall 0.91 is consistent with that. Numeric questions with 0.84 overlap still score 0.43, so overlap alone does not explain the failures; the dominant failure is hub sections.
- **Why it matters:** Lexical stacks look better than they will on real user phrasing; BGE-M3 gains will be underestimated on these categories and the paraphrase category (0.22) is the only real semantic test.
- **Recommendation:** Rewrite at least half of lookup/numeric questions with low overlap (target mean under 0.4); add real, de-identified past queries if available.
- **How to verify:** Report recall in overlap buckets (under 0.3, 0.3-0.6, over 0.6).

### [Low] Dead or hard-coded parameters
- **Evidence:** `generation.effort`, `generation.max_tokens`, `generation.refusal_fallback` and `privacy.deidentify` are in tunables.py but have no retrieval effect; `benchmark.HYPER_KEYS` hard-codes the list and `validate_golden` hard-codes chunking 400/50 (harmless: it only maps sections). `hnsw_ef` is a no-op in embedded Qdrant. HNSW build params (`m=16`, `ef_construct=200`, store.py:22-23) are hard-coded and not in tunables. The Qdrant RRF weights and `rrf_k` only matter when the two branches disagree; the sweep gave deltas under 0.01 (interval includes zero). The pool in `hybrid_search` is cut to `limit=top_k` after fusion, so `top_k_retrieve` is both the per-branch and the final fused size (matches the tunables help text). `keep_latest_effective` runs after the cut, so dropped hits cannot be refilled (CLAUDE.md notes this); harmless now but wasteful with many versions.
- **Recommendation:** No change now. When the corpus grows, expose HNSW `m`/`ef_construct` only if latency or recall on the large corpus needs it.

## Hyperparameter table
| Parameter | Current | Detectable on this corpus/golden set? | Recommendation |
|---|---|---|---|
| `chunking.child_tokens` (config.yaml) | 150 | Barely: only 9 sections exceed 150 tokens, 0 exceed 400; effect measured with the offline scorer only | Keep 150 provisionally; re-verify on the real stack and a long-document corpus |
| `chunking.overlap_tokens` | 25 | No: overlap applies only to multi-chunk sections (9 of 56) and was within noise (200/0 vs 200/50: 0.399 vs 0.397) | Keep 25 |
| `retrieval.top_k_retrieve` | 50 | No: pool (50 per branch) is about the size of the corpus (64 chunks); 30/50/100 identical | Keep 50; re-test on a corpus of at least 5k chunks |
| `retrieval.top_k_final` | 6 | Yes, but monotone (more k = more recall); precision capped | Keep 6; decide on answer correctness and tokens |
| `retrieval.rrf_k` | 60 | No: 5 to 200 changed utility by at most 0.004 (intervals include 0) | Keep 60 |
| `retrieval.dense_weight` / `sparse_weight` | 1.0 / 1.0 | No on offline (not significant, scorer-dependent); tunable on the real stack | Sweep 0.5-2.0 per branch on real stack by category; start with sparse 1.5 only if numeric recall is low |
| `retrieval.hnsw_ef` | 128 | No: 16, 128, 512 identical (embedded Qdrant, 64 vectors) | Keep 128; test only on a server index of 5k+ chunks |
| `rerank.min_score` | 0.2 | No on offline stack (score distributions overlap, abstain_acc 4%); only meaningful for the reranker that produced the scores | Calibrate on real cross-encoder scores (see finding 1); no value proposed yet |
| `generation.*`, `privacy.deidentify` | high / 1024 / true / true | Not a retrieval parameter | Out of scope |
| (hard-coded) context prefix `[title > section] (effective date)` in chunking.py | on | Not evaluated; affects embedding and rerank text | Ablate with and without date on the real stack |
| (hard-coded) HNSW `m=16`, `ef_construct=200` | fixed | No | Leave |

## What not to tune (yet)
- `top_k_retrieve`, `hnsw_ef`: the pool covers the whole corpus; results are identical across the grid.
- `rrf_k`, RRF weights: effects are under 0.01 utility with intervals through zero on the offline stack; they depend on the real scorer.
- `chunking.overlap_tokens` and any chunk size above 150: only 9 sections are long enough to be split at all.
- `rerank.min_score` from offline results: those scores do not describe the production reranker.
- Do not use precision@k for selection (capped at 1/k with one relevant passage).

## Proposed evaluation plan
1. **Real-stack baseline first.** Run `eval/benchmark.py --stack real` and `eval/sweep.py --stack real` (needs the BGE-M3 and reranker downloads; not done here). Keep the offline run only as a regression check.
2. **Grow the golden set** to about 400 questions (answerable at least 300): 60 lookup, 60 paraphrase (overlap under 0.3), 40 numeric/table, 40 hard negatives, 30 multi-section (with any-of `alt_expect`), 30 version (including a future-dated and a same-heading pair), 40 role (both roles, both audiences), 80 unanswerable (including near-miss topics, not only "capital of France"). Interval for recall near 0.8 at n=300 is about +/-4.5 points; paired differences of about 4-5 points then become detectable.
3. **Splits:** freeze a test split (30-40%) that nobody inspects per question; sweep on dev only; look at test once per release (as `sweep.py` already does). Stratify the split by category, and keep paraphrases of the same question on the same side to avoid leakage between dev and test.
4. **Corpus:** add long documents with tables and numeric facts, at least 300 sections, so chunking, top_k_retrieve and hnsw_ef have something to measure.
5. **Sweep design:** one parameter at a time (as now), then a small joint grid over the top two (for example sparse_weight x chunk size); paired bootstrap per question. Selection metric: `utility` (already penalises refusing answerable questions); report recall@3/6/10, per-category recall and abstain_acc/false_abstain alongside it. Add answer-level correctness and tokens per answer for top_k_final.
6. **Abstention:** pick `rerank.min_score` as the threshold meeting a false-abstain budget on dev answerable questions, and then report abstain_acc on test.
7. **Overfitting guard:** only adopt a value if its dev interval is above zero and the single test check does not drop (existing rule); record cfg_id and golden sha with every result (registry already does).

## Not checked
- BGE-M3 dense/sparse behaviour, bge-reranker-v2-m3 score distributions, real latency and real Qdrant server behaviour (payload indexes, HNSW at scale). All numbers above are from the offline stack; the logic findings (corpus size vs pool, label validity, filters, caps on precision) transfer; absolute recall, abstention thresholds, RRF/weight effects and the chunk-size effect do not.
- Live Claude answers (citation validity, faithfulness), triage regexes, and the dashboard/telemetry code.
- Real user traffic and phrasing; the golden questions are synthetic and written against the corpus.
- `releases/*.tar.gz` snapshots were not re-run; I read registry.json only (v1 offline: recall 0.653, abstain_acc 0.0).
- Mechanism of the chunk-size effect was not isolated with an ablation (for example a length-normalised scorer).
