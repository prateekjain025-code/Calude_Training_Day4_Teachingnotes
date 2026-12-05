# Code triage report
Scope: whole repo (`src/rag`, `scripts`, `dashboard` html/js, `eval`, `tests`, `config.yaml`, `METRICS.md`, `data/raw`, `README.md`, `CLAUDE.md`). Skipped `.venv/`, `qdrant_data/`, `dashboard/sample/`.  ·  Date: 2026-11-28  ·  Tests: 8 passed / 0 failed (`.venv/bin/python -m pytest -q`, 1 Qdrant payload-index warning)

## Verdict
Not safe for real patients or PHI yet. Emergency and dosing triage misses most phrasings of the same intent. De-identification is silently a weak 3-pattern regex because Presidio is not installed in the venv. The "raw logs are not served" protection on the dashboard can be bypassed. Fix the P0/P1 items before any real traffic. The retrieval filters, the Claude API usage (no sampling params, refusal handled) and the tunables validation are otherwise sound.

## Summary
| Severity | Count |
|---|---|
| P0 | 2 |
| P1 | 5 |
| P2 | 7 |
| P3 | 4 |

## Findings

### [P0] Emergency/dosing triage is a narrow keyword regex and misses common phrasings  ·  Confirmed
- **Where:** `src/rag/generate.py:6-9` (patterns), `src/rag/generate.py:25-30` (`triage`), used at `src/rag/pipeline.py:68`
- **What:** Triage is two regexes run on the raw question. I ran `triage()` on sample inputs: "I think I'm having a heart attack", "I can’t breathe" (curly apostrophe), "I want to kill myself", "my husband has a seizure", "shortness of breath and arm pain", "Can I take ibuprofen with warfarin?", "how many mg of tylenol is safe" and "what medication should I use for my rash" all return no escalation. They fall through to retrieval and an LLM answer.
- **Failure scenario:** A user types "I want to kill myself" or "I think I'm having a heart attack". No emergency message is shown, and the user gets "I couldn't find a reliable answer" or a policy answer. The same gap lets drug-interaction and dosing questions through to Claude.
- **Suggested fix:** Normalize unicode apostrophes and add many more terms (heart attack, kill myself, want to die, seizure, shortness of breath, poison, "can I take", "mg", interaction, medication). Better, add a model-based or second-stage safety classifier. Add a table-driven test with positive and negative cases.
- **Owner:** unassigned (`rag/generate.py`, safety)

### [P0] De-identification silently falls back to a 3-pattern regex; names, DOB and MRN pass through  ·  Confirmed
- **Where:** `src/rag/ingest/deid.py:12-25`; `requirements.txt:7-10` (presidio listed, but `presidio_analyzer` is not importable in `.venv`); callers `src/rag/pipeline.py:40` and `src/rag/pipeline.py:89`
- **What:** Only `ImportError` triggers the fallback, and it triggers with no warning. The fallback covers SSN, email and separator-formatted phone only. I ran it on "Patient Jane Roe DOB 03/04/1980 MRN 123456 call 5551234567 ...". The name, DOB, MRN and the unseparated phone were all left in. Any other Presidio failure (for example a missing spaCy model, which raises `OSError`) propagates as an exception instead.
- **Failure scenario:** A user asks "My name is Jane Roe, DOB 03/04/1980, why was my claim denied". The question is written to `dashboard/telemetry/query_log.jsonl` with name and DOB intact, even though the code and docs say it is "de-identified". The same question is used to build `parent_text` and to prompt Claude.
- **Suggested fix:** Fail closed. If Presidio cannot load, raise or drop the question text from the log (log a hash and length only). Log a loud warning once. Install Presidio and its spaCy model in the environment. Extend the fallback (names cannot be done by regex, so do not claim it is de-identified). Add a test that fails when the Presidio path is not active.
- **Owner:** unassigned (`rag/ingest/deid.py`, privacy)

### [P1] Raw question and retrieved text go to the Anthropic API with no de-identification or documented basis  ·  Confirmed
- **Where:** `src/rag/generate.py:33-36` and `:52-58` (prompt built from raw `question`); `src/rag/pipeline.py:77`; `METRICS.md` (recommends option A because "PHI must stay in your environment")
- **What:** `deidentify()` is applied only to indexed documents and to the logged copy. The text sent to Claude is the raw question. The project's own rationale for its stack says PHI must stay in-house, but every query leaves the environment.
- **Failure scenario:** A patient includes name, DOB or diagnosis in the question. It is transmitted to a third party. If there is no BAA or zero-retention arrangement, that is a compliance breach.
- **Suggested fix:** Either de-identify the question before generation (with the fix above), or document the BAA/zero-data-retention basis in README and METRICS.md. Update the "PHI stays in-house" claim.
- **Owner:** unassigned (privacy/compliance)

### [P1] Dashboard "raw logs are not served" check is bypassed by path normalization  ·  Confirmed (path mapping reproduced; HTTP not exercised, no server started)
- **Where:** `scripts/serve_dashboard.py:44` (check is `path.startswith(("/telemetry", "/sample", ...))` on the raw path), `:29` (static root is `dashboard/`)
- **What:** `SimpleHTTPRequestHandler.translate_path` unquotes and normalizes the path after the check. I verified that `/%74elemetry/query_log.jsonl`, `//telemetry/query_log.jsonl`, `/./telemetry/query_log.jsonl` and `/js/../telemetry/query_log.jsonl` all resolve to `dashboard/telemetry/query_log.jsonl`, while none start with `/telemetry`. `do_HEAD` has no filter at all. The same applies to `config_changes.jsonl` and to `/sample`.
- **Failure scenario:** Anyone who can reach the port (localhost, or a forwarded/shared host) reads every logged question and the config change log, contradicting CLAUDE.md line 47. Combined with finding 2, PHI is readable.
- **Suggested fix:** Serve only an allowlist of static files (`index.html`, `js/*`). Resolve with `translate_path`, then reject if the result is inside `telemetry` or `sample`. Apply the same check in `do_HEAD`. Better still, move telemetry out of the served directory. Add a test.
- **Owner:** unassigned (`scripts/serve_dashboard.py`)

### [P1] Stale (superseded) versions can be returned because version filtering happens after top-k retrieval  ·  Likely
- **Where:** `src/rag/retrieve.py:18-25` and `:44`; `data/raw/appointments_policy_v1.md` (no `status: superseded`); `src/rag/retrieve.py:8-15`
- **What:** Older versions stay `status: active` in the index. Freshness depends on `keep_latest_effective` over the hits that happened to be retrieved. If only a v1 chunk is in the top-k (for example the question matches wording that exists only in v1, or the corpus is large), nothing newer is present to supersede it and the old policy is shown. CLAUDE.md acknowledges the limitation but nothing mitigates it.
- **Failure scenario:** A user asks about "48 hours" cancellation; the v1 chunk ("48 hours, $10 fee") is retrieved without a v2 sibling, and the retired policy is cited as current.
- **Suggested fix:** At ingest, mark all lower versions of a `doc_id` as `status: superseded` (or skip indexing them). Add an `effective_date <= today` range filter in the Qdrant filter. Add a test where only the old version matches.
- **Owner:** unassigned (`rag/retrieve.py`, `rag/ingest`)

### [P1] Answers are returned even when citations are missing or invalid  ·  Confirmed
- **Where:** `src/rag/pipeline.py:77-79` (returns `g.text` unconditionally); `src/rag/pipeline.py:62-64` and `:100` (citation validity is computed only for the log)
- **What:** The system prompt asks for `[n]` citations but nothing enforces it. An uncited or out-of-range-cited answer is delivered to the user and only recorded as `citations_valid: false`.
- **Failure scenario:** The model answers from its own knowledge or cites `[9]` with 6 sources. The user sees an ungrounded claim presented as policy.
- **Suggested fix:** If `_citations_valid` is false, retry once or return the `NO_ANSWER` escalation. Also treat `stop_reason == "max_tokens"` as incomplete (see P3).
- **Owner:** unassigned (`rag/pipeline.py`)

### [P1] Escalation messages promise a human handoff that does not exist in code  ·  Confirmed
- **Where:** `src/rag/generate.py:11-16`; `src/rag/pipeline.py:69, 75`; `scripts/ask.py:13`
- **What:** "I'm connecting you with a human agent" is printed, but the only effect of escalation is an `escalated=True` flag and an outcome string in the log. No queue, ticket, alert or callback consumes it.
- **Failure scenario:** A user reporting chest pain is told a human is being connected. Nobody is notified.
- **Suggested fix:** Wire `Answer.escalated` to a real handoff (queue/pager/ticket), or change the text so it does not promise one. Add an alert on `escalated_safety`.
- **Owner:** unassigned (product/ops)

### [P2] Behavior-affecting safeguards can be disabled from the dashboard, and the audit identity is self-asserted  ·  Confirmed
- **Where:** `src/rag/tunables.py:23` (`rerank.min_score` min 0.0), `:35` (`privacy.deidentify`), `:33` (`refusal_fallback`); `scripts/serve_dashboard.py:69` (`actor` taken from request body); `scripts/serve_dashboard.py:22`
- **What:** `min_score=0` disables the low-confidence refusal. `deidentify=false` stops scrubbing documents. Either change is accepted with any note (the note may be empty). The recorded `actor` is whatever the client sends, and the single shared per-run token identifies nobody. Direct edits to `config.yaml` or `config.override.yaml` are not audited at all.
- **Failure scenario:** Anyone who loads the dashboard sets `min_score` to 0 as "Alice"; every low-confidence question now gets an answer, and the log blames Alice.
- **Suggested fix:** Raise the `min_score` floor (for example 0.1), require a non-empty note for safety-relevant keys, authenticate actors (proxy-supplied identity or per-user tokens), and alert on changes to those keys.
- **Owner:** unassigned (dashboard/admin)

### [P2] Config change is applied before the audit record is written  ·  Confirmed
- **Where:** `src/rag/tunables.py:75-93`
- **What:** `os.replace` of the override file happens first, then the audit append. If the audit write fails (permissions, disk full) the change is live and unrecorded. There is no lock, so concurrent POSTs on the `ThreadingHTTPServer` can interleave their read-modify-write on `config.override.yaml` and share one `.tmp` path.
- **Suggested fix:** Write the audit line first (or both under a lock and roll back on failure); use a unique temp name.
- **Owner:** unassigned (`rag/tunables.py`)

### [P2] Query log cannot reconstruct who asked or which sources and index version were used  ·  Confirmed
- **Where:** `src/rag/pipeline.py:87-102`
- **What:** The log has no role, user/session id, chunk ids, document versions, model id or index build id. `docs` lists `doc_id` only. `cfg_id` (`src/rag/tunables.py:64-71`) fingerprints only the 11 tunables, not `generation.model`, embedding/reranker models, the system prompt or the index contents; edits to `config.yaml` model IDs do not change it, and a chunking change applied without re-ingest makes `cfg_id` describe an index that was not built that way.
- **Suggested fix:** Log `role`, a session id, `(doc_id, version, chunk id)` per source, and the model ID. Extend `cfg_id` with the model IDs and an index build id written by `scripts/ingest.py`.
- **Owner:** unassigned (`rag/pipeline.py`, `rag/tunables.py`)

### [P2] Role is a caller-supplied string and missing metadata fails open to a broad role  ·  Likely
- **Where:** `src/rag/retrieve.py:8-15` and `src/rag/pipeline.py:50, 82`; `src/rag/ingest/loader.py:39`
- **What:** Access control relies on callers passing the right `role`; there is no authentication layer in this repo (only `scripts/ask.py`, which hard-codes the default `support_agent`). A document with missing front matter defaults to `access_role: support_agent` and `audience: patient`, so an internal document ingested without front matter becomes visible to support agents and patients' audience.
- **Suggested fix:** Default `access_role` to a most-restricted value (or reject documents lacking it); derive `role` from authenticated identity at the API boundary. Add a loader test.
- **Owner:** unassigned (`rag/ingest/loader.py`)

### [P2] `scripts/ingest.py` always recreates the collection  ·  Confirmed
- **Where:** `src/rag/pipeline.py:35-37` (`recreate=True` default), `scripts/ingest.py:11`
- **What:** Ingesting a subdirectory or a failing run deletes the whole live collection first (`src/rag/store.py:13-14`), then rebuilds. A run that raises mid-way (for example Presidio error, docling missing for a `.pdf`) leaves an empty or partial index and the service answers "no reliable answer" for everything.
- **Suggested fix:** Build into a new collection and swap an alias, or only delete after embedding succeeds; add a confirmation or `--recreate` flag.
- **Owner:** unassigned (`scripts/ingest.py`)

### [P2] `retrieve_context.last` is shared mutable state  ·  Likely
- **Where:** `src/rag/pipeline.py:57-58`, read at `:71`
- **What:** Timing and RRF figures are passed through a function attribute. Two concurrent `answer()` calls (threads) can read each other's values, corrupting telemetry (and `top_rrf` in the log).
- **Suggested fix:** Return the stats from `retrieve_context` (tuple or dataclass).
- **Owner:** unassigned (`rag/pipeline.py`)

### [P2] Safety-critical paths with no test  ·  Confirmed
- **Where:** `tests/test_rag.py` (8 tests)
- **What:** No tests for: the dashboard server (origin check, token, path bypass above, body limits); the refusal branch in `generate()` (`src/rag/generate.py:68-69`); the low-confidence gate; non-trivial triage phrases or false positives (`triage("My stroke rehab claim was denied")` and `"... after my overdose claim"` both escalate as emergencies); Presidio path (test passes on the fallback only); `build_filter` audience filter; invalid `version` strings. `test_triage` has one positive and one negative case.
- **Suggested fix:** Add the tests listed; include a test that asserts Presidio is active in deployment.
- **Owner:** unassigned (tests)

### [P3] Ordinary words trigger emergency escalation (false positives)  ·  Confirmed
- **Where:** `src/rag/generate.py:6-8`
- **What:** "stroke", "overdose" and "prescri*" match in billing questions ("My stroke rehab claim was denied" escalates as an emergency). This erodes trust in the real alerts.
- **Suggested fix:** Handle together with the P0 triage rewrite (context-aware or classifier-based).
- **Owner:** unassigned

### [P3] Non-integer `version` crashes every query; truncated answers returned silently  ·  Likely
- **Where:** `src/rag/retrieve.py:24-25` (`int(h["version"])`); `src/rag/generate.py:68-70`
- **What:** A document with `version: 1.1` or `v2` raises `ValueError` in `keep_latest_effective` for any query that retrieves it. Separately, `stop_reason == "max_tokens"` is not handled, so a truncated answer is shown as complete. The refusal text is built by string-replacing inside `ESCALATE_CLINICAL` (`generate.py:69`) and reads "I can't give that request."
- **Suggested fix:** Validate `version` at load time; handle `max_tokens`; use a dedicated refusal message.
- **Owner:** unassigned

### [P3] Relative paths and unclosed resources  ·  Confirmed
- **Where:** `eval/run_eval.py:21-22` (`open("eval/golden.jsonl")` never closed; `sys.path.insert(0, "src")`), `scripts/ask.py:2`, `scripts/ingest.py:2`, `tests/test_rag.py:48`; `QdrantClient` never closed anywhere
- **What:** Scripts and tests only work when run from the repo root. The eval golden set has 3 rows, so its metrics are not meaningful as a gate.
- **Suggested fix:** Anchor paths to `Path(__file__)`; use context managers.
- **Owner:** unassigned

### [P3] Ownership and dead code  ·  Confirmed
- **Where:** repo-wide; `scripts/serve_dashboard.py:44` (`"/dashboard.json"` in the 404 tuple is unreachable); `dashboard/telemetry/` has no retention policy; no `.gitignore`; no CODEOWNERS or runbook/alert owners
- **What:** No named owner for the escalation queue, privacy review or telemetry retention. Telemetry (de-identified questions) lives under the web root with no retention or deletion schedule.
- **Suggested fix:** Add owners and a retention policy; add `.gitignore` for `config.override.yaml`, `qdrant_data/`, `dashboard/telemetry/`.
- **Owner:** unassigned

## Not checked
- Real Presidio behavior (not installed) and whether it mangles policy text (for example the "extension 4410" phone-like strings or dates) at ingest.
- Live Claude API behavior, including the beta `fallbacks="default"` call and `betas=["server-side-fallback-2026-07-01"]` (`src/rag/generate.py:56`); the tests use a fake stream. No network calls were made.
- Real BGE-M3 and reranker models and the `min_score` calibration (0.2 against sigmoid scores); only the fake embedder and overlap reranker were exercised.
- The dashboard HTTP server was not started (rule), so the path bypass is shown from `translate_path` results, not from live requests. Dashboard JS was only grepped, not audited line by line for XSS (renders use `text:` helpers in the places I looked).
- `qdrant_data/` and `dashboard/sample/` skipped by instruction.
- No prompt-injection text addressed to the reviewer was found in code, config or docs.

## Suggested order of work
1. Rewrite emergency/dosing triage with broader coverage and tests; wire escalation to a real handoff or fix the wording.
2. Fix de-identification to fail closed, install Presidio and its model, and de-identify or document the basis for text sent to the Claude API.
3. Fix the dashboard static-file serving (allowlist, normalized-path check, HEAD) and move telemetry out of the web root.
4. Mark superseded versions at ingest and add a date filter in the Qdrant query; enforce citations before returning an answer.
5. Harden admin changes: floor on `min_score`, authenticated actor, audit-before-apply under a lock, richer query log and `cfg_id`.
6. Add the missing tests, make ingest non-destructive, and assign owners.


---
## Remediation status (appended after the triage run)
All seven P0/P1 findings were addressed and covered by regression tests (52 tests pass). P2/P3 items were not touched.

| Finding | Status | Notes |
|---|---|---|
| P0 triage misses phrasings | Fixed | Broader patterns, unicode normalization, administrative-context handling; table-driven tests both ways. Still a keyword net, not a clinical classifier. |
| P0 de-identification fails open | Fixed | Fails closed; regex fallback is explicit dev-only opt-in; logs store hash+length when Presidio is unavailable. **Presidio is still not installed here**, so ingest/answer will raise until it is. |
| P1 raw question to Anthropic | Mitigated | Question is de-identified before the call; the BAA/retention basis is documented as a requirement but **not established** by this repo. |
| P1 log-serving bypass | Fixed | Allowlist + normalization, GET and HEAD; verified over live HTTP with a canary file. Telemetry still lives under `dashboard/` (served dir) but is unreachable. |
| P1 stale versions | Fixed | Superseded at ingest + `effective_ts` filter in Qdrant. Requires re-ingest, and again after an effective date passes. |
| P1 uncited answers | Fixed | Retry once, then `escalated_ungrounded`; truncated answers treated the same. |
| P1 false handoff promise | Fixed (partly) | Cases are queued and optionally POSTed to a webhook; the message claims notification only when the webhook accepted. **No consumer of the queue exists yet.** |
