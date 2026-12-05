# Changelog

## v1 - 2026-11-28
First versioned release. Snapshot: `releases/rag-v1.tar.gz`.

**Included**
- Hybrid RAG for a healthcare support agent: Markdown ingestion, hierarchical chunking, BGE-M3 dense + sparse, Qdrant with RRF fusion, cross-encoder rerank, Claude answers with `[n]` citations.
- Admin dashboard (3 tabs): best 6-step combination with KPIs, editable hyperparameters (validated, audit-logged), and telemetry with hyperparameter-change markers.
- `code-triage` subagent (`.claude/agents/code-triage.md`) and the first triage report (`reports/TRIAGE_REPORT_1_before_fixes.md`).

**Fixed in v1 (from triage report 1)**
- Emergency/dosing triage: broader phrasings, no false alarms on billing questions.
- De-identification fails closed; the question is de-identified before it is sent to Claude; logs hold only a hash when Presidio is unavailable.
- Dashboard server serves an allowlist only; encoded and `../` paths to telemetry return 404 (GET and HEAD).
- Superseded and future-dated document versions are excluded at ingest/query time.
- Uncited, mis-cited or truncated answers are retried once, then escalated.
- Escalations are queued (`handoff/queue.jsonl`) and optionally POSTed to a webhook; users are told a human was notified only when it was.

**Known limits**
- Presidio is not installed in the dev environment, so ingest/answer raise until it is.
- Nothing consumes the handoff queue by default.
- Triage is keyword-based, not a clinical classifier.
- Claude API (BAA/retention) suitability for real PHI is not established by this repo.
- Not yet exercised against the real models or the live Claude API.

## v2 - 2026-11-28
Retrieval quality release, driven by the retrieval triage report (`reports/RETRIEVAL_TRIAGE_REPORT_1_v2.md`). Snapshot: `releases/rag-v2.tar.gz`.

**Changed**
- Chunk size 400 -> 150 tokens and overlap 50 -> 25. Chosen on the dev split by `eval/sweep.py` (utility +0.052, 95% interval above zero) and confirmed once on the frozen test split.
- Clinical staff can now read patient-facing documents as well as clinician ones (`access.role_visibility`); support agents still cannot read clinician documents. Role-restricted question recall 0.62 -> 0.75.
- The top-k cut counts distinct sections, not chunks, so several chunks of one long section can no longer crowd out other sources.
- `parent_id` now includes the document version, so two versions of a section can never be merged.
- Loader rejects malformed `version` and `effective_date` instead of silently defaulting.
- Triage no longer treats administrative refill, pharmacy and transfer questions as clinical; real medication questions still escalate.

**Added**
- Retrieval benchmark (`eval/benchmark.py`): recall, MRR, NDCG, abstention, leakage checks, per-category and dev/test results, paired bootstrap intervals, and a golden-label validator.
- Golden set grown from 3 to 129 questions across 8 categories (lookup, paraphrase, numeric, hard negative, multi-section, version, role, unanswerable), 60/40 dev/test split, section-level labels and `must_not` leakage checks.
- Sample corpus (`data/sample_corpus`, 15 synthetic files including two long documents, so chunk size is measurable).
- Hyperparameter sweep (`eval/sweep.py`) with adoption rules that refuse to bake scorer-dependent values (abstention threshold, RRF weights) into defaults.
- Tunable RRF dense and sparse weights (default 1.0 each, unchanged behaviour).
- Admin dashboard: Versions and change log tab (KPIs and hyperparameters per version) and Files and chat tab (sample files, validated uploads, chat showing retrieved sources and scores).
- `retrieval-triage` subagent (`.claude/agents/retrieval-triage.md`); `scripts/make_release.py` and `scripts/benchmark_versions.py`.

**Measured vs v1** (same 129 questions, offline stack, paired bootstrap): MRR +0.059, NDCG +0.051, utility +0.051 (all intervals above zero); recall +0.040 (within noise).

**Known limits**
- All benchmark numbers come from the offline lexical stack. Numeric-cell questions (recall 0.43) and version-sensitive questions (0.25) did not improve. Re-run `python eval/sweep.py --stack real` with BGE-M3 before trusting any tuned value in production.
- The abstention threshold is uncalibrated: the offline scorer cannot separate answerable from unanswerable questions. Calibrate `rerank.min_score` on the real reranker.
- Recall still rises with `top_k_final` (6 -> 10 gives +0.19 on dev); that is a token-cost decision left to the operator.
- The chat sandbox answers with Claude only when credentials exist and Presidio is installed; otherwise it is retrieval-only.
- Open items from triage report 2 (admin settings can disable safety features, re-index wipes the live collection before it succeeds, handoff failure can mask the emergency message) are not fixed in v2.

## v3 - 2026-11-28
Evaluation-hardening release, driven by the second retrieval triage (`reports/RETRIEVAL_TRIAGE_REPORT.md`; the earlier report is kept as `reports/RETRIEVAL_TRIAGE_REPORT_1_v2.md`). Snapshot: `releases/rag-v3.tar.gz`.

**Changed**
- No hyperparameter changed. The triage found no value that the offline stack can justify changing (chunk size 150/25, `top_k_retrieve`, `rrf_k`, `hnsw_ef`, RRF weights and `rerank.min_score` are all kept).

**Added**
- Version test coverage: a `payment_plans` document family (v1 superseded, v2 current, v3 future-dated, same headings) and 12 new version questions (g130-g141) whose `must_not` forbids both the stale and the future version. Golden set 129 -> 141 questions; sample corpus 15 -> 18 files.
- Test that disables index-time `mark_superseded` and checks the query-time guard alone keeps stale and future versions out.

**Fixed**
- `eval/benchmark.py --validate` let a future-dated version overwrite the current one as the label target; it now skips future-dated versions.

**Known limits (open from triage report 3)**
- Still unmeasured on the real stack: absolute recall, `rerank.min_score` calibration (offline: 1 of 28 unanswerable questions abstains), chunk-size effect, RRF weights. Run `eval/benchmark.py --stack real` and `eval/sweep.py --stack real`.
- Corpus (about 70 chunks) is too small for `top_k_retrieve`, `hnsw_ef` and `rrf_k` to show an effect.
- Hard-negative (14), role (12) and multi-section (6) questions are still too few to detect a regression; an any-of `alt_expect` label is not implemented.
