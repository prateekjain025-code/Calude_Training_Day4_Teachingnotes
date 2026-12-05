# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

Use the project venv (`.venv/`); scripts and tests add `src/` to `sys.path` themselves, so there is no install step for the package.

```
.venv/bin/python -m pytest                                  # all tests (no model downloads needed)
.venv/bin/python -m pytest tests/test_rag.py::test_triage   # single test
.venv/bin/python scripts/ingest.py data/raw                 # (re)build the index; recreates the collection
.venv/bin/python scripts/ask.py "question"                  # needs ANTHROPIC_API_KEY + real models
.venv/bin/python eval/run_eval.py                           # recall@k / MRR on eval/golden.jsonl
```

```
.venv/bin/python eval/benchmark.py               # offline retrieval benchmark of the current code
.venv/bin/python eval/sweep.py                   # hyperparameter sweep (dev split; test checked once)
.venv/bin/python scripts/make_release.py vN      # snapshot -> releases/rag-vN.tar.gz
.venv/bin/python scripts/benchmark_versions.py   # per-version KPIs + hyperparameters -> releases/registry.json
.venv/bin/python scripts/seed_sample_data.py     # synthetic telemetry -> dashboard/sample/
.venv/bin/python scripts/serve_dashboard.py      # KPI dashboard at http://127.0.0.1:8000
```

No linter or build step is configured. `requirements.txt` lists model deps (FlagEmbedding, sentence-transformers, presidio) that are heavy (~2GB) and not needed for tests; `docling` is needed only for PDF/DOCX/HTML ingestion and is not listed.

## Architecture

Healthcare support-agent hybrid RAG. All behavior is driven by `config.yaml` (loaded by `rag/config.py`); the flow is orchestrated in `src/rag/pipeline.py`:

1. **Ingest** (`ingest/loader.py`, `ingest/deid.py`): Markdown with YAML front matter (`doc_id`, `version`, `effective_date`, `audience`, `access_role`, `status`) -> optional PHI scrubbing (Presidio, regex fallback).
2. **Chunking** (`chunking.py`): hierarchical. Parent = heading section; child = ~400-token window with a `[title > section path]` prefix. Tables and fenced blocks are never split. Only the child text is embedded; `parent_text` is stored in the payload and later given to the LLM.
3. **Index** (`store.py`): one Qdrant collection with named vectors `dense` and `sparse`. Chunk IDs are uuid5 of doc/section/index/version, so re-ingesting is idempotent.
4. **Query** (`answer()` in `pipeline.py`): `generate.triage` regex escalation (emergency/dosing) *before any retrieval* -> `retrieve.hybrid_search` (dense + sparse prefetch fused with RRF inside Qdrant, filtered by role/status) -> `keep_latest_effective` (client-side: drops future-dated and superseded versions per `doc_id`) -> cross-encoder rerank -> refuse/escalate if top score < `rerank.min_score` -> `expand_to_parents` -> Claude answer with `[n]` citations.

Key design points:
- `Embedder` (`embeddings.py`) and `Reranker` (`rerank.py`) are interfaces. `FakeEmbedder` / `OverlapReranker` exist so tests run offline; `embedding.backend: fake` in config does the same for scripts. New backends (e.g. Voyage) plug in here via `make_embedder`.
- Access control and version freshness are enforced at retrieval time, not in the prompt. Version filtering happens after Qdrant, so it only sees the retrieved top-k.
- Embedded Qdrant (`qdrant.path`) is dev-only: payload indexes are no-ops there (warning is expected). Set `qdrant.url` to use a server.
- The Claude model ID comes from `generation.model` in config, not code.

## Admin dashboard

`dashboard/index.html` + `dashboard/js/*.js` (ES modules, no build step; one module per tab, shared `charts.js`/`kpi.js`/`util.js`) fetch `/dashboard.json`, which `scripts/serve_dashboard.py` rebuilds per request via `scripts/build_dashboard_data.py` from `dashboard/telemetry/` (live) or `dashboard/sample/` (synthetic, from `scripts/seed_sample_data.py`). The server process caches imported Python, so restart it after editing the scripts or `src/rag`.

- **Telemetry writers:** `pipeline.answer()` logs one record per query (streamed first-token latency, tokens, retrieval/rerank ms, `cfg_id`); `eval/run_eval.py` appends eval runs; `scripts/ingest.py` writes `index_stats.json`. Only de-identified question text is logged. Tests must keep `telemetry.enabled=False` (see `_cfg()` in `tests/test_rag.py`) or they would write into the live dashboard data.
- **Hyperparameters** are declared once in `src/rag/tunables.py` (schema, bounds, cross-field rules, `cfg_id` fingerprint, audit-logged `apply_changes`). `load_config()` merges `config.override.yaml` over `config.yaml`; pass `overrides=False` for pristine defaults. The form in tab 2 is generated from that schema, so a new tunable needs a `TUNABLES` entry plus code that reads it.
- **Do not add `temperature`/`top_p`/`top_k` to Claude calls:** the API rejects them. Generation is controlled by `generation.effort` and `max_tokens`; `generate.generate()` streams so first-word latency can be measured.
- `METRICS.md` is parsed (the `## 2. Scores` table, `**X (recommended)**`, and the `## 4. Recommended combination` table); changing those layouts breaks tabs 1's panels.
- `POST /api/hyperparams` requires the `X-Admin-Token` returned by same-origin `GET /dashboard.json` and rejects foreign `Origin`; raw `/telemetry` and `/sample` files return 404.

## Safety invariants (do not weaken without a replacement)
- `deidentify()` fails closed; logging, the LLM prompt and indexing all depend on that. Tests get a fake Presidio from the autouse fixture in `tests/conftest.py`; use the `no_presidio` fixture to test the unavailable path.
- Static serving in `scripts/serve_dashboard.py` is an allowlist (`index.html`, `js/*.js`) resolved after normalization; add files there deliberately. Keep telemetry/handoff data out of `dashboard/js`.
- Escalations must go through `handoff.request_handoff`; never tell the user a human was contacted unless it returned `notified=True`.
- Tests must not write to `dashboard/telemetry`, `handoff/` or `config.override.yaml` (set `telemetry.enabled=False` and `handoff.queue_path=os.devnull` in test configs).

## Versioning
`VERSION` holds the current release label (shown in the dashboard header); `CHANGELOG.md` lists what each version contains; `releases/rag-<version>.tar.gz` is a restorable snapshot (no git repo here). Bump `VERSION`, add a changelog entry and cut a new snapshot for each release.

## Retrieval evaluation (read before tuning anything)
- `data/sample_corpus` + `eval/golden.jsonl` (129 questions, dev/test) are the shared benchmark; `data/raw` is only the unit-test fixture. After editing either, run `python eval/benchmark.py --validate` (also a test) and re-run `scripts/benchmark_versions.py`.
- `eval/benchmark.py` is deliberately self-contained and only uses APIs present in every release, because `benchmark_versions.py` runs each old snapshot's own code through the *current* benchmark. Do not make it depend on new `rag` APIs.
- Selection metric `utility` scores an abstained answerable question as 0 (an earlier version did not and rewarded refusing everything). `sweep.py` adopts only changes whose dev interval is above zero and refuses to adopt scorer-dependent values (`rerank.min_score`, RRF weights, `top_k_final`).
- Offline-stack numbers are for regression and logic checks, not production quality. Role visibility lives in `access.role_visibility` (config only, not live-tunable).
- `rag/sandbox.py` backs the dashboard's chat/upload tab: untrusted uploads (name/size/control-char/PHI-pattern/front-matter validation), in-memory only, no telemetry or handoff, Claude only with credentials **and** Presidio. All `/api/kb/*` and `/api/chat` routes need the admin token and a local Origin.
