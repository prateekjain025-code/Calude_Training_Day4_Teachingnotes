# Healthcare support hybrid RAG

Pipeline: triage (emergency/dosing escalation) -> Qdrant hybrid (BGE-M3 dense + sparse, RRF) with role/status filters
-> latest-version filter -> cross-encoder rerank -> low-confidence gate -> parent-section expansion -> Claude answer with citations.

## Setup
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # model deps: ~2GB download
    export ANTHROPIC_API_KEY=...
    .venv/bin/python scripts/ingest.py data/raw
    .venv/bin/python scripts/ask.py "How late can I cancel without a fee?"
    .venv/bin/python eval/run_eval.py
    .venv/bin/python -m pytest

Docs are Markdown with YAML front matter (doc_id, title, version, effective_date, audience, access_role, status).
PDF/DOCX/HTML need `docling`. Set `qdrant.url` in config.yaml to use a Qdrant server (embedded mode is dev-only;
payload indexes only take effect on a server). Set `embedding.backend: fake` for model-free smoke runs.

## Privacy, safety and escalation (read before using real data)
- **De-identification fails closed.** Presidio and a spaCy model are required: `pip install presidio-analyzer presidio-anonymizer && python -m spacy download en_core_web_lg`. Without them `scripts/ingest.py` and `answer()` raise `DeidentificationUnavailable` instead of using weaker scrubbing. `privacy.allow_regex_fallback: true` is a dev-only opt-in for non-PHI data; it cannot find names, DOBs or most IDs.
- **What leaves your environment:** the retrieved passages and the de-identified question are sent to the Claude API. Confirm your Anthropic agreement (BAA / retention terms) covers this before using patient data; this repo does not establish it.
- **Logs:** the question is logged only when it could be de-identified; otherwise only a hash and length are stored.
- **Triage** (`generate.triage`) is a keyword safety net biased toward escalating. It is not a clinical classifier; consider adding a model-based second check.
- **Escalations are recorded** in `handoff/queue.jsonl` (case id, reason, urgency, de-identified question). Set `HANDOFF_WEBHOOK_URL` to push them to an on-call system. The user is told a human was notified only if the webhook accepted the case. **Nothing reads the queue file by default**: wire it to a real on-call process before launch.
- **Answers must be grounded:** an uncited, mis-cited or truncated answer is retried once, then escalated as `escalated_ungrounded`.
- **Document versions:** at ingest, older effective versions of a `doc_id` are marked superseded and future-dated ones are excluded at query time. Re-ingest after an effective date passes. Re-run `scripts/ingest.py` after upgrading, because the index now stores `effective_ts`.

## Retrieval evaluation and tuning
    .venv/bin/python eval/benchmark.py --validate      # check every golden label against the corpus
    .venv/bin/python eval/benchmark.py                 # offline benchmark of the current code (no model downloads)
    .venv/bin/python eval/sweep.py                     # one-parameter-at-a-time sweep on the dev split; test split checked once
    .venv/bin/python eval/run_eval.py                  # real stack (BGE-M3 + cross-encoder); appends to dashboard telemetry
- **Corpus:** `data/sample_corpus/` (15 synthetic files, no PHI; two long documents so chunk size matters). `data/raw/` is the tiny fixture the unit tests use.
- **Golden set:** `eval/golden.jsonl`, 129 questions in 8 categories, 60/40 dev/test, each with a role, section-level `expect` labels and optional `must_not` leakage checks. Change hyperparameters on dev only; look at test once per decision.
- **Offline stack caveat:** the benchmark and sweep default to a hashed bag-of-words embedder and a word-overlap reranker. They exercise the pipeline logic, but absolute scores, the abstention threshold and RRF weights do **not** transfer to BGE-M3. Re-run with `--stack real` before changing production defaults.
- **Versions:** `VERSION`, `CHANGELOG.md`, `scripts/make_release.py vN` (snapshot), `scripts/benchmark_versions.py` (measures every snapshot with its own code on the same questions into `releases/registry.json`, which tab 4 of the dashboard shows).
- Triage reports: `reports/RETRIEVAL_TRIAGE_REPORT.md` (made by the `retrieval-triage` agent) and the earlier code-triage reports.

## Admin dashboard
    .venv/bin/python scripts/seed_sample_data.py      # synthetic data in dashboard/sample/ (re-run to refresh timestamps)
    .venv/bin/python scripts/serve_dashboard.py       # http://127.0.0.1:8000, --source auto|live|sample

Five tabs:
1. **Best combination & KPIs** - the recommended 6-step stack (parsed from `METRICS.md` section 4) plus first-word latency, throughput, generation speed, recall@k, precision@k, MRR, NDCG@k, RRF k, chunk size, tokens/query, faithfulness, citation/escalation rate, and WER.
2. **Hyperparameters** - edit top-k, RRF k, HNSW ef, rerank threshold, chunk size/overlap, effort, max tokens, refusal fallback, de-identification. Saved to `config.override.yaml` (merged over `config.yaml`) and audit-logged to `dashboard/telemetry/config_changes.jsonl`. Chunk and de-identify changes need `scripts/ingest.py` to be re-run.
3. **Telemetry** - KPI trends with hyperparameter changes marked on every chart, KPIs per hyperparameter set, the change log, recent queries.
4. **Versions & change log** - `CHANGELOG.md` rendered per version, with the key retrieval KPIs and the hyperparameters side by side across versions, the paired change with a 95% interval, and a per-question-type breakdown.
5. **Files & chat** - the sample files plus your own uploads (synthetic `.md`/`.txt` only; PHI-looking content is rejected) and a chat that shows the retrieved passages with their fusion and rerank scores. Answers come from Claude only when credentials exist **and** Presidio is installed; otherwise the chat is retrieval-only. "Rebuild" re-indexes with the current hyperparameters so you can watch a setting change the results.

`temperature`, `top_p` and `top_k` (sampling) are not tunable: the Claude API rejects them (HTTP 400). Effort and max tokens are the generation controls.

`/dashboard.json` is rebuilt on every request (UI auto-refreshes every 30s) from:
- `dashboard/telemetry/query_log.jsonl` - written by `pipeline.answer()`: de-identified question, outcome, first-word latency (streamed), tokens, retrieval/rerank time, top RRF score, hyperparameter-set id
- `dashboard/telemetry/eval_runs.json` - appended by `eval/run_eval.py` (recall, precision, MRR, NDCG; WER if `eval/asr_pairs.jsonl` exists; faithfulness stays null until a judge/human supplies it)
- `dashboard/telemetry/index_stats.json` - written by `scripts/ingest.py` (actual chunk sizes)
- the Scores and Recommended-combination tables in `METRICS.md`

`auto` shows live data once any query is logged, otherwise sample data (badge says which). KPI targets are starting guesses in `scripts/build_dashboard_data.py`. Saving needs a per-run admin token that only the same-origin page can read; the server binds to 127.0.0.1 only. Note: the server imports its code at start, so restart it after editing the scripts.
