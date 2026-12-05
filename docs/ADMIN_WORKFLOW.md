# Healthcare Support RAG: admin workflow

Audience: the admin or operator who maintains the knowledge base, retrieval quality and releases.
All commands run from the project root with `.venv/bin/python`. Current release: see `VERSION`.

## Overview

Rendered image: [diagrams/admin_workflow.png](diagrams/admin_workflow.png) (vector: [admin_workflow.svg](diagrams/admin_workflow.svg), source: [admin_workflow.mmd](diagrams/admin_workflow.mmd)).

```mermaid
flowchart TD
    A[1. Update knowledge base] --> B[2. Validate and re-index]
    B --> C[3. Benchmark]
    C --> D{Quality OK?}
    D -- no --> E[4. Triage and tune]
    E --> F[5. Apply fixes / hyperparameters]
    F --> C
    D -- yes --> G[6. Release]
    G --> H[7. Monitor dashboard]
    H --> I[8. Review escalations]
    I --> A
```

## 1. Update the knowledge base
- Add or edit Markdown files with YAML front matter: `doc_id`, `title`, `version`, `effective_date`, `audience`, `access_role`, `status`.
- A new version of a document keeps the same `doc_id` and gets a higher `version` and a new `effective_date`. Older effective versions are superseded automatically at index time. A future-dated version stays hidden until its date.
- Do not put real PHI in the corpus. De-identification fails closed, but the regex fallback does not remove names or most identifiers; install Presidio before using real data.
- To try files without touching the index, use the dashboard "Files and chat" tab (in-memory, validated, no telemetry or handoff).

## 2. Validate and re-index
```
.venv/bin/python eval/benchmark.py --validate      # every golden label must match the corpus
.venv/bin/python scripts/ingest.py data/raw        # recreates the collection
```
- Re-ingest whenever a document's effective date passes, because superseding is decided at index time.
- Ingest recreates the collection. Run it when no live traffic depends on the index.
- Ingest writes `index_stats.json` for the dashboard.

## 3. Benchmark
```
.venv/bin/python -m pytest                          # logic, safety and regression floors
.venv/bin/python eval/benchmark.py                  # recall, MRR, NDCG, abstention, leaks
.venv/bin/python eval/benchmark.py --stack real     # needs BGE-M3 and the cross-encoder
```
- Leaks (restricted or superseded documents returned) must be 0.
- Offline-stack numbers are for regression only. Confirm any change on the real stack before relying on it.

## 4. Triage and tune
- Ask the `retrieval-triage` agent for a ranked plan: `reports/RETRIEVAL_TRIAGE_REPORT.md`. Earlier reports are kept as `RETRIEVAL_TRIAGE_REPORT_1_v2.md`; copy a report before re-running the agent, because it overwrites.
- Ask the `code-triage` agent for security, PHI and test-coverage findings: `reports/TRIAGE_REPORT.md`.
- Sweep hyperparameters: `.venv/bin/python eval/sweep.py` (dev split; the test split is checked once). Adopt only changes whose dev interval is above zero. Do not adopt scorer-dependent values (`rerank.min_score`, RRF weights, `top_k_final`) from the offline stack.

## 5. Apply changes
- Live-tunable values: dashboard tab 2 (validated, audit-logged, written to `config.override.yaml`). Defaults live in `config.yaml`.
- Role visibility (`access.role_visibility`) is config only.
- Never set `temperature`, `top_p` or `top_k` on Claude calls; the API rejects them.
- Keep safety features on: de-identification, triage escalation, citation retry.

## 6. Release
```
echo vN > VERSION                                    # then add a CHANGELOG.md entry
.venv/bin/python scripts/make_release.py vN          # releases/rag-vN.tar.gz
.venv/bin/python scripts/benchmark_versions.py       # registry: KPIs and hyperparameters per version
```
- The dashboard "Versions and change log" tab compares every version on the same golden set and hyperparameters.
- Restart the dashboard server after editing `scripts/` or `src/rag`.

## 7. Monitor
```
.venv/bin/python scripts/serve_dashboard.py          # http://127.0.0.1:8000
```
- Tab 1: best combination and KPIs. Tab 2: hyperparameters. Tab 3: telemetry (first-token latency, tokens, retrieval and rerank time, hyperparameter-change markers). Plus Versions and Files/chat tabs.
- Settings changes need the admin token from same-origin `GET /dashboard.json`; foreign origins are rejected.
- Telemetry holds only de-identified question text.

## 8. Review escalations
- Emergency and dosing questions are escalated before any retrieval. Low-confidence answers (top rerank score below `rerank.min_score`) are refused or escalated.
- Every escalation is recorded in `handoff/queue.jsonl` (and optionally POSTed to a webhook). The system tells a user a human was notified only when the handoff succeeded.
- Nothing consumes the queue by default: assign an owner to work it and define a response time.
- Feed the missed or wrongly refused questions back into the golden set and the knowledge base (step 1).

## Checklist per change
- [ ] Files validated, no PHI
- [ ] Tests pass, leaks = 0
- [ ] Benchmark compared with the previous version
- [ ] Real-stack check for any tuned value
- [ ] `VERSION`, `CHANGELOG.md`, snapshot and registry updated
- [ ] Dashboard reviewed after deploy; escalation queue owner confirmed

## Open items (from the triage reports)
- `rerank.min_score` is not calibrated on the real reranker.
- Admin settings can disable safety features, re-index wipes the live collection before it succeeds, and a handoff failure can mask the emergency message (triage report 2, not fixed).
- Hard-negative, role and multi-section golden questions are too few to detect regressions.
