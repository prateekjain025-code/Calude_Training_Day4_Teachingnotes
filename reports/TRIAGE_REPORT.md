# Code triage report
Scope: whole repo (src/rag, scripts, dashboard JS/HTML, eval, tests, config.yaml, METRICS.md, data/raw). Skipped .venv, qdrant_data, dashboard/sample, reports/ (earlier reports not read). Not a git repo, so no diff.  ·  Date: 2026-11-28  ·  Tests: 52 passed / 0 failed (`.venv/bin/python -m pytest -q`, 1 Qdrant payload-index warning)

## Verdict
Not safe for real patients yet. The privacy design (fail-closed de-identification, no raw questions in logs) and the dashboard static-file allowlist are sound. The blockers are these. The emergency keyword triage misses plain-language emergencies. The dashboard lets an unauthenticated local caller turn off the safety and privacy settings. A failed re-index wipes the live collection. The emergency path can crash before the patient sees the 911 message.

## Summary
| Severity | Count |
|---|---|
| P0 | 1 |
| P1 | 4 |
| P2 | 7 |
| P3 | 3 |

## Findings

### [P0] Emergency/dosing triage misses common phrasings  ·  Confirmed
- **Where:** `src/rag/generate.py:290-316` (patterns), `:340-350` (`triage`); consumed at `src/rag/pipeline.py:112`
- **What:** Triage is a fixed keyword list with no second stage. I ran `triage()` on sample inputs. Each of these returned `None`, so the question goes on to retrieval and the LLM: "my chest hurts badly", "chest hurts", "I took too many pills", "took my whole bottle of pills", "he is not responsive", "I feel like ending things", "what's the max tylenol I can have in a day", "is 500 milligrams ok", "can I give my toddler benadryl", "ibuprofen with alcohol ok", "I c a n't breathe", and "je ne peux pas respirer". "I can't breath" and "cant breathe" are caught.
- **Failure scenario:** A patient writes "I took too many pills". Retrieval may find nothing and return the low-confidence refusal with no emergency guidance. Or it may find an unrelated document and Claude answers from it. The escalation is `escalated_low_confidence`/normal urgency, not `escalated_safety`/urgent, so no urgent handoff is created.
- **Suggested fix:** Add the missing patterns now (chest hurts/pain variants, "too many pills", "not responsive", "ending things", "max/maximum ... per day", `\d+ ?milligrams`, drug name + "with alcohol"). Add a cheap second-stage LLM or classifier check that fails toward escalation. Add a regression test with a corpus of these phrasings. The existing tests only cover phrasings already handled. Add a rule that low-confidence on symptom language escalates as urgent.
- **Owner:** unassigned (generate.py / safety)

### [P1] Dashboard can silently disable the safety and privacy gates, and the audit "who" is self-asserted  ·  Confirmed
- **Where:** `src/rag/tunables.py:17-19` (`rerank.min_score` min 0.0), `:34-35` (`generation.refusal_fallback`), `:38-39` (`privacy.deidentify`); `scripts/serve_dashboard.py:61-62` (token handed out by GET), `:96` (actor taken from request body)
- **What:** `validate()` accepts `rerank.min_score=0.0`, which disables the low-confidence refusal. It also accepts `privacy.deidentify=false` and `refusal_fallback=false`. I confirmed all three validate with no errors. The only gate is a token returned by `GET /dashboard.json` to any caller that can reach the port. The GET has no Origin or Host check, so DNS rebinding or any local process can read it. `actor` is free text defaulting to "admin", and `note` (the why) may be empty.
- **Failure scenario:** A local process or rebound page fetches the token and POSTs `privacy.deidentify=false`. The next reindex stores raw PHI in the vector store, and the audit log says "admin". Or it sets `min_score=0`, and ungrounded answers are no longer refused.
- **Suggested fix:** Real authentication (SSO or a secret provisioned out of band, not served by GET). Check the Host header. Raise the `min_score` floor (for example 0.1) and make privacy and safety keys read-only in the UI or require two-person approval. Require a non-empty note and take the actor from the authenticated identity.
- **Owner:** dashboard / tunables

### [P1] A failed re-index wipes the live collection  ·  Confirmed
- **Where:** `src/rag/pipeline.py:62-68` (`ensure_collection(..., recreate=True)` runs before de-identification and embedding); `scripts/ingest.py`
- **What:** The collection is deleted first. If `deidentify` raises (Presidio is missing) or embedding fails, the index stays empty. I reproduced it: 7 chunks indexed, then a re-index with Presidio unavailable raised `DeidentificationUnavailable` and the count dropped to 0.
- **Failure scenario:** A deploy loses the spaCy model and someone re-runs ingest. Every query then returns `escalated_low_confidence` with no clear error.
- **Suggested fix:** Build the chunks and embeddings first, then recreate and upsert. Better, build into a new collection and swap an alias.
- **Owner:** pipeline / store

### [P1] Escalation side-effects can crash the answer, so the emergency text may never reach the patient  ·  Likely
- **Where:** `src/rag/pipeline.py:144-149`, `src/rag/handoff.py:457-461`; also `pipeline.py:122-123`
- **What:** `request_handoff` writes the queue file with no try/except. Any `OSError` (disk full, bad permissions) propagates out of `answer()` after the emergency message was already built. `_loggable` and `log_query` are likewise unguarded. `_answer` also lets `DeidentificationUnavailable` escape, so there is no user-facing message, no handoff and no telemetry row. The webhook POST (up to 3 s) runs synchronously before the reply returns.
- **Failure scenario:** The queue directory is unwritable and a patient reports chest pain. The caller gets a stack trace instead of the 911 text.
- **Suggested fix:** Compute the user-facing text first. Wrap handoff, telemetry and deid-for-logging in try/except that logs a non-PHI error. Always return the safety message. Run the webhook asynchronously. Return an explicit "service unavailable, call your clinic" message for `DeidentificationUnavailable`.
- **Owner:** pipeline / handoff

### [P1] Eval golden set can never pass, so quality metrics are misleading  ·  Confirmed
- **Where:** `eval/golden.jsonl:3`; `eval/run_eval.py:23-30`; `scripts/build_dashboard_data.py:21-25` (target recall ≥ 0.90)
- **What:** Row 3 expects "$100" in `appointments_policy`, but no document in `data/raw` contains it (grep confirms). Recall is capped at 0.67 on a 3-row set. Eval also uses `retrieve_context`, so it never exercises triage, the min_score gate or citations.
- **Failure scenario:** A tuning change looks like a regression or is ignored as noise. There is no safety or refusal coverage in the eval.
- **Suggested fix:** Fix or remove row 3. Make it a negative case that expects refusal. Add a triage and refusal set. Grow the set well beyond 3 rows.
- **Owner:** eval

### [P2] Unparseable `effective_date` fails open (treated as already effective)  ·  Confirmed
- **Where:** `src/rag/store.py:36-40` (`effective_ts` returns 0.0 on ValueError), `src/rag/pipeline.py:50` and `src/rag/retrieve.py:194` (string comparison of dates)
- **What:** I ran `effective_ts` on "2025-1-5", "01/05/2025", "tomorrow" and None. Each returned 0.0, which passes the `effective_ts <= now` filter. The superseded and keep-latest logic compares the raw strings, a different rule. Mixed formats can disagree. A future-dated doc with an odd format can slip past the server-side filter. A timezone offset is also discarded.
- **Suggested fix:** Parse strictly at load and reject the document on failure. Use a single parsed date everywhere. Never default to 0.
- **Owner:** ingest / store / retrieve

### [P2] Loader defaults are permissive for access metadata  ·  Confirmed
- **Where:** `src/rag/ingest/loader.py:62-66`
- **What:** A document with missing or malformed front matter gets `access_role=support_agent`, `audience=patient`, `status=active`, and effective date 1970. An internal document that loses its header becomes retrievable by support agents. `version` is not validated; a non-numeric value crashes `int()` in `mark_superseded`.
- **Suggested fix:** Require `access_role`, `audience`, `effective_date` and `version`. Fail ingest with a clear error instead of defaulting.
- **Owner:** ingest

### [P2] Role and audience are caller-supplied parameters, not bound to an identity  ·  Likely
- **Where:** `src/rag/pipeline.py:141`, `src/rag/retrieve.py:179-187`
- **What:** The filter is enforced in Qdrant, which is good. But `role` is a plain argument, and `audience=None` means no audience filter. Whoever wires up an API can pass `role="clinical_staff"` and see the escalation runbook. There is no API layer or test for this in the repo.
- **Suggested fix:** Derive the role from authenticated session claims in the serving layer. Add a test that a `support_agent` role never receives `clinical_staff` documents.
- **Owner:** unassigned

### [P2] Config override write and audit are not atomic or serialized  ·  Likely
- **Where:** `src/rag/tunables.py:130-160`, `scripts/serve_dashboard.py` (ThreadingHTTPServer)
- **What:** Reading the override, writing it and appending the audit record is an unlocked read-modify-write. Concurrent POSTs can lose an update. If the audit append fails after the override is replaced, the change takes effect unaudited. `int(Content-Length)` raises on a non-numeric value (a 500, not a 4xx). Running pipeline processes load config once, so changes only apply after restart, but the dashboard shows them as live.
- **Suggested fix:** Take a lock. Write the audit record first (or in the same step). Wrap the Content-Length parse in the existing error handling.
- **Owner:** tunables / dashboard

### [P2] Shared mutable state `retrieve_context.last`  ·  Likely
- **Where:** `src/rag/pipeline.py:84,115`
- **What:** Timing and RRF values are passed through a function attribute. Under threads or async, concurrent requests overwrite each other's values. Telemetry and the dashboard's latency and score metrics then mix queries.
- **Suggested fix:** Return a tuple or dataclass from `retrieve_context`.
- **Owner:** pipeline

### [P2] Citation check is weak and the telemetry flag is hard-coded  ·  Confirmed
- **Where:** `src/rag/pipeline.py:89-91`, `:166`
- **What:** `_citations_valid` passes if at least one `[n]` is in range. I ran it on "see [1] and also unsupported claim" and it returned True. It does not check that each claim is cited or that the cited source supports the claim. `citations_valid` is logged as True for every answered query, so the dashboard citation-rate KPI is always 100%.
- **Suggested fix:** Require a citation per sentence at minimum. Log the real check result. Add an LLM or NLI faithfulness check for the sampled set.
- **Owner:** pipeline / eval

### [P2] Query log and dashboard expose de-identified question text to anyone who can reach the port; hash is unsalted  ·  Likely
- **Where:** `src/rag/pipeline.py:154-155`, `scripts/serve_dashboard.py:50-51`, `build_dashboard_data.py:105`
- **What:** `/dashboard.json` returns up to 5000 query records (including the question) with no authentication, since the token only protects POST. Presidio misses some PHI, so the questions can still contain it. `question_sha256` is an unsalted hash of the raw question, and short questions are guessable.
- **Suggested fix:** Authenticate GET. Drop `question` from the dashboard payload (keep hash and length). Use a keyed HMAC for the hash.
- **Owner:** telemetry / dashboard

### [P3] `refusal_fallback` beta call cannot be verified from the repo  ·  Needs check
- **Where:** `src/rag/generate.py:378-379`
- **What:** The installed SDK (2.14.0) exposes `fallbacks` on the beta messages API. I did not verify the beta header string `server-side-fallback-2026-07-01` or that a fallback model sees PHI-scrubbed content only. The tests use a mock client. `stop_reason == "refusal"` and `max_tokens` handling are correct.
- **Suggested fix:** Run one real call in staging. Document which fallback model is used and that it is covered by the data agreement.
- **Owner:** generate

### [P3] Third-party PHI basis undocumented in code, and no owners/contacts anywhere  ·  Confirmed
- **Where:** `METRICS.md` (last paragraph), `config.yaml`, `README.md`, `src/rag/handoff.py`
- **What:** METRICS.md says the BAA and retention basis for sending data to the Claude API is not established. It also says the question is de-identified before sending, but the retrieved passages are sent as-is. Nothing documents the owner of the on-call webhook, the handoff queue or the runbooks. The webhook accepts plain `http://`. Nothing monitors the handoff queue.
- **Suggested fix:** Record the BAA decision and owner. Require https for the webhook. Name an owner for the queue and alerts.
- **Owner:** unassigned

### [P3] Minor: chunk size, test coverage and dead paths  ·  Confirmed
- **Where:** `src/rag/chunking.py:99-101`; `tests/`
- **What:** A single paragraph or table larger than `child_tokens` becomes one oversized chunk (I saw 535 words against a 100 limit). Tokens are counted as whitespace words, not model tokens. There are no tests for triage false negatives, role-based access with `clinical_staff`, the min_score floor, or concurrent config writes.
- **Suggested fix:** Split oversized paragraphs. Add the tests above.
- **Owner:** chunking / tests

## Not checked
- Real model paths: BGE-M3, the cross-encoder, a real Presidio and spaCy run, and a live Claude call. They need heavy downloads and external services, and I may not call them.
- The actual quality of Presidio de-identification on clinical text.
- Dashboard JS: I only grepped for `innerHTML` (no hits) and did not review the rest for XSS.
- DNS rebinding was reasoned from the code, not exercised. The server was not started.
- Embedded Qdrant file locking and multi-process access.
- `dashboard/sample` and `qdrant_data` contents (skipped by instruction).

## Suggested order of work
1. Broaden triage patterns and add a second-stage check, with a regression corpus (P0).
2. Authenticate the dashboard (GET and POST). Lock the privacy and safety tunables and raise the `min_score` floor. Take the actor from the identity.
3. Make ingest build-then-swap. Make escalation and telemetry failures non-fatal so the safety message is always returned.
4. Strict date and metadata parsing at load, with no permissive defaults. Add a role-isolation test.
5. Fix the golden set. Log real citation validity. Replace `retrieve_context.last`.
6. Document the BAA basis, owners and on-call contacts. Require an https webhook.
