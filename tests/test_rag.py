import os
from qdrant_client import QdrantClient

from rag.chunking import chunk_document
from rag.config import load_config
from rag.embeddings import FakeEmbedder
from rag.generate import ESCALATE_EMERGENCY, triage
from rag.ingest.deid import deidentify
from rag.ingest.loader import load_dir
from rag.pipeline import index_documents, retrieve_context
from rag.rerank import OverlapReranker
from rag.retrieve import keep_latest_effective


def _cfg():
    cfg = load_config(overrides=False)
    cfg["qdrant"]["collection"] = "t"
    cfg["telemetry"]["enabled"] = False          # tests must never write into the live dashboard data
    cfg["handoff"]["queue_path"] = os.devnull    # ...or the live handoff queue
    return cfg


def test_table_is_atomic_and_prefixed():
    text = "# Doc\n\n## Fees\nIntro para.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n\nAfter."
    chunks = chunk_document("d", text, {"title": "Doc"}, child_tokens=5, overlap_tokens=0)
    tbl = [c for c in chunks if "| a | b |" in c.text]
    assert len(tbl) == 1 and "| 3 | 4 |" in tbl[0].text
    assert all(c.text.startswith("[Doc") for c in chunks)


def test_latest_version_only():
    hits = [{"doc_id": "x", "version": 1, "effective_date": "2023-01-01"},
            {"doc_id": "x", "version": 2, "effective_date": "2025-01-01"},
            {"doc_id": "x", "version": 3, "effective_date": "2999-01-01"}]
    assert [h["version"] for h in keep_latest_effective(hits, "2026-01-01")] == [2]


def test_triage():
    assert triage("I have chest pain") == ESCALATE_EMERGENCY
    assert triage("what is a deductible") is None


def test_deid_fails_closed_without_presidio(no_presidio):
    import pytest
    from rag.ingest.deid import DeidentificationUnavailable
    with pytest.raises(DeidentificationUnavailable):
        deidentify("Jane Roe DOB 03/04/1980")
    out = deidentify("SSN 123-45-6789 DOB 03/04/1980 MRN 123456 call 5551234567", allow_fallback=True)   # explicit dev opt-in
    assert not any(x in out for x in ("123-45-6789", "03/04/1980", "123456", "5551234567"))


def test_end_to_end_filters_and_versions():
    cfg, emb = _cfg(), FakeEmbedder()
    client = QdrantClient(":memory:")
    index_documents(client, emb, cfg, load_dir("data/raw"))
    top = retrieve_context(client, emb, OverlapReranker(), cfg, "late cancellation fee 24 hours")
    assert top and top[0]["doc_id"] == "appointments_policy" and top[0]["version"] == 2
    assert all(h["version"] == 2 for h in top if h["doc_id"] == "appointments_policy")              # retired version excluded
    assert all(h["doc_id"] != "escalation_runbook" for h in top)  # wrong role excluded
    clin = retrieve_context(client, emb, OverlapReranker(), cfg, "nurse line extension", role="clinical_staff")
    assert any(h["doc_id"] == "escalation_runbook" for h in clin)


def test_answer_logs_telemetry(tmp_path):
    import json
    from types import SimpleNamespace as NS
    from rag.pipeline import answer
    cfg, emb = _cfg(), FakeEmbedder()
    cfg["telemetry"] = {"enabled": True, "path": str(tmp_path)}
    cfg["rerank"]["min_score"] = 0.1
    client = QdrantClient(":memory:")
    index_documents(client, emb, cfg, load_dir("data/raw"))
    from contextlib import contextmanager

    @contextmanager
    def fake_stream(**kw):
        assert "temperature" not in kw and kw["output_config"]["effort"] == "high"
        yield NS(text_stream=iter(["24 hours ", "[1]"]),
                 get_final_message=lambda: NS(stop_reason="end_turn", usage=NS(input_tokens=900, output_tokens=12)))
    llm = NS(messages=NS(stream=fake_stream), beta=NS(messages=NS(stream=lambda **kw: fake_stream(**kw))))
    a = answer(client, emb, OverlapReranker(), llm, cfg, "late cancellation fee 24 hours")
    b = answer(client, emb, OverlapReranker(), llm, cfg, "I have chest pain")
    rows = [json.loads(l) for l in (tmp_path / "query_log.jsonl").read_text().splitlines()]
    assert [r["outcome"] for r in rows] == ["answered", "escalated_safety"]
    assert rows[0]["citations_valid"] is True and rows[1]["citations_valid"] is None
    assert a.outcome == "answered" and b.escalated
    assert rows[0]["ttft_ms"] is not None and rows[0]["input_tokens"] == 900 and rows[0]["output_tokens"] == 12
    assert rows[0]["cfg_id"].startswith("cfg-") and rows[0]["top_rrf"] is not None


def test_metrics():
    from rag.metrics import ndcg_at_k, precision_at_k, reciprocal_rank, wer
    assert wer("the cat sat", "the cat sat") == 0 and abs(wer("the cat sat", "the bat") - 2 / 3) < 1e-9
    assert precision_at_k([1, 0, 1, 0]) == 0.5 and reciprocal_rank([0, 0, 1]) == 1 / 3
    assert ndcg_at_k([1, 0, 0]) == 1.0 and ndcg_at_k([0, 1, 0]) < 1.0


def test_tunables_validation_and_audit(tmp_path, monkeypatch):
    import json
    from rag import tunables
    monkeypatch.setattr(tunables, "OVERRIDE_PATH", tmp_path / "o.yaml")
    import rag.config as c
    monkeypatch.setattr(c, "OVERRIDE_PATH", tmp_path / "o.yaml")
    cur = load_config(overrides=False)
    _, err = tunables.validate({"retrieval.top_k_final": 500, "temperature": 0.2, "generation.effort": "turbo"}, cur)
    assert set(err) == {"retrieval.top_k_final", "temperature", "generation.effort"}
    _, err = tunables.validate({"retrieval.top_k_final": 80}, cur)       # exceeds top_k_retrieve (50)
    assert "retrieval.top_k_final" in err
    r = tunables.apply_changes({"retrieval.rrf_k": 30, "chunking.child_tokens": 300}, "tune", "tester", telemetry_dir=tmp_path)
    assert r["ok"] and r["reindex"] == ["chunking.child_tokens"]
    assert load_config()["retrieval"]["rrf_k"] == 30
    log = [json.loads(l) for l in (tmp_path / "config_changes.jsonl").read_text().splitlines()]
    assert log[0]["changes"]["retrieval.rrf_k"] == [60, 30] and log[0]["cfg_before"] != log[0]["cfg_after"]
    tunables.apply_changes({}, "back to defaults", "tester", reset=True, telemetry_dir=tmp_path)
    assert load_config()["retrieval"]["rrf_k"] == 60 and not (tmp_path / "o.yaml").exists()


# ---------------------------------------------------------------- P0: triage
EMERGENCY_OR_CLINICAL = [
    "I think I'm having a heart attack", "I want to kill myself", "my child had a seizure", "I can’t breathe",
    "shortness of breath and arm pain", "my husband has a seizure", "I'm having a stroke, will insurance cover it?",
    "Can I take ibuprofen with warfarin", "how many mg of tylenol is safe", "what medication should I use for my rash",
    "I took too many pills, overdose?", "SEVERE   BLEEDING that won't stop",
]
ADMINISTRATIVE = [
    "stroke rehab claim", "How long does a claim take?", "What is a deductible?", "does my plan cover heart attack treatment",
    "Why was my claim denied for diagnosis code 123", "How late can I cancel without a fee?", "Do telehealth visits need photo ID?",
    "prescription coverage under my plan", "What is the specialist no-show fee?", "Can I reschedule online?",
]


def test_triage_catches_real_phrasings():
    assert [q for q in EMERGENCY_OR_CLINICAL if not triage(q)] == []


def test_triage_does_not_fire_on_administrative_questions():
    assert [q for q in ADMINISTRATIVE if triage(q)] == []


# ---------------------------------------------------------------- P0: de-identification
def test_answer_sends_deidentified_question_to_claude_and_logs_it_clean(tmp_path):
    import json
    from types import SimpleNamespace as NS
    from contextlib import contextmanager
    from rag.pipeline import answer
    cfg, emb = _cfg(), FakeEmbedder()
    cfg["telemetry"] = {"enabled": True, "path": str(tmp_path)}
    cfg["rerank"]["min_score"] = 0.0
    client = QdrantClient(":memory:")
    index_documents(client, emb, cfg, load_dir("data/raw"))
    sent = []

    @contextmanager
    def stream(**kw):
        sent.append(kw["messages"][0]["content"])
        yield NS(text_stream=iter(["24 hours [1]"]), get_final_message=lambda: NS(stop_reason="end_turn", usage=NS(input_tokens=1, output_tokens=1)))
    llm = NS(messages=NS(stream=stream), beta=NS(messages=NS(stream=lambda **kw: stream(**kw))))
    answer(client, emb, OverlapReranker(), llm, cfg, "My name is Jane Roe, late cancellation fee 24 hours")
    assert "Jane Roe" not in sent[0] and "<PERSON>" in sent[0]
    row = json.loads((tmp_path / "query_log.jsonl").read_text())
    assert "Jane Roe" not in json.dumps(row) and row["question_sha256"] and row["question_chars"] > 0


def test_without_presidio_nothing_raw_is_logged_or_sent(tmp_path, no_presidio):
    import json
    import pytest
    from rag.ingest.deid import DeidentificationUnavailable
    from rag.pipeline import _loggable, answer
    assert _loggable("Jane Roe has chest pain") is None            # logged as hash/length only
    cfg, emb = _cfg(), FakeEmbedder()
    cfg["rerank"]["min_score"] = 0.0
    client = QdrantClient(":memory:")
    cfg["privacy"]["deidentify"] = False                           # index fixture docs without needing Presidio
    index_documents(client, emb, cfg, load_dir("data/raw"))
    llm = object()                                                  # must never be called
    with pytest.raises(DeidentificationUnavailable):
        answer(client, emb, OverlapReranker(), llm, cfg, "late cancellation fee 24 hours")


def test_indexing_refuses_when_deid_required_but_unavailable(no_presidio):
    import pytest
    from rag.ingest.deid import DeidentificationUnavailable
    with pytest.raises(DeidentificationUnavailable):
        index_documents(QdrantClient(":memory:"), FakeEmbedder(), _cfg(), load_dir("data/raw"))


# ---------------------------------------------------------------- P1: stale versions
def test_superseded_version_never_returned_even_if_only_it_matches():
    from rag.ingest.loader import Document
    from rag.pipeline import mark_superseded
    old = Document("p", "# P\n\n## Refunds\nzebra refund window is 48 hours.", {"title": "P", "version": 1, "effective_date": "2023-01-01", "audience": "patient", "access_role": "support_agent", "status": "active"})
    new = Document("p", "# P\n\n## Refunds\nThe window is 24 hours.", {**old.meta, "version": 2, "effective_date": "2025-01-01"})
    future = Document("p", "# P\n\n## Refunds\nunicorn window is 12 hours.", {**old.meta, "version": 3, "effective_date": "2999-01-01"})
    marked = {d.meta["version"]: d.meta["status"] for d in mark_superseded([old, new, future], today="2026-01-01")}
    assert marked == {1: "superseded", 2: "active", 3: "active"}
    cfg, emb = _cfg(), FakeEmbedder()
    client = QdrantClient(":memory:")
    index_documents(client, emb, cfg, [old, new, future])
    for q in ("zebra refund window 48 hours", "unicorn window 12 hours"):
        top = retrieve_context(client, emb, OverlapReranker(), cfg, q)
        assert top and all(h["version"] == 2 for h in top), q      # old: superseded; future: not yet effective


# ---------------------------------------------------------------- P1: citations, handoff
def _llm(texts, stop="end_turn"):
    from contextlib import contextmanager
    from types import SimpleNamespace as NS
    calls = iter(texts)

    @contextmanager
    def stream(**kw):
        t = next(calls)
        yield NS(text_stream=iter([t]), get_final_message=lambda: NS(stop_reason=stop, usage=NS(input_tokens=10, output_tokens=5)))
    return NS(messages=NS(stream=stream), beta=NS(messages=NS(stream=lambda **kw: stream(**kw))))


def _ready(tmp_path):
    from rag.pipeline import answer  # noqa: F401
    cfg, emb = _cfg(), FakeEmbedder()
    cfg["rerank"]["min_score"] = 0.0
    cfg["handoff"]["queue_path"] = str(tmp_path / "q.jsonl")
    client = QdrantClient(":memory:")
    index_documents(client, emb, cfg, load_dir("data/raw"))
    return cfg, emb, client


def test_uncited_answer_is_retried_then_escalated(tmp_path):
    from rag.pipeline import answer
    cfg, emb, client = _ready(tmp_path)
    q = "late cancellation fee 24 hours"
    a = answer(client, emb, OverlapReranker(), _llm(["Probably 24 hours.", "Still no citation."]), cfg, q)
    assert a.outcome == "escalated_ungrounded" and a.escalated and "24 hours" not in a.text and a.input_tokens == 20
    ok = answer(client, emb, OverlapReranker(), _llm(["Probably 24 hours.", "It is 24 hours [1]."]), cfg, q)
    assert ok.outcome == "answered" and "[1]" in ok.text                          # retry with reminder rescued it
    bad = answer(client, emb, OverlapReranker(), _llm(["Cited wrongly [99]."] * 2), cfg, q)
    assert bad.outcome == "escalated_ungrounded"
    cut = answer(client, emb, OverlapReranker(), _llm(["Cut off [1]"] * 2, stop="max_tokens"), cfg, q)
    assert cut.outcome == "escalated_ungrounded"                                   # truncated is not an answer


def test_escalation_is_recorded_and_user_told_only_if_notified(tmp_path, monkeypatch):
    import json
    from rag import handoff
    from rag.pipeline import answer
    cfg, emb, client = _ready(tmp_path)
    monkeypatch.delenv("HANDOFF_WEBHOOK_URL", raising=False)
    a = answer(client, emb, OverlapReranker(), object(), cfg, "I think I'm having a heart attack")
    case = json.loads((tmp_path / "q.jsonl").read_text().splitlines()[0])
    assert a.outcome == "escalated_safety" and case["urgency"] == "urgent" and case["case_id"] == a.case_id
    assert "human agent has been notified" not in a.text and "connecting you" not in a.text   # no false promise
    monkeypatch.setenv("HANDOFF_WEBHOOK_URL", "https://oncall.example/hook")
    posted = []
    monkeypatch.setattr(handoff, "_post", lambda url, payload, timeout=3.0: posted.append(payload) or True)
    b = answer(client, emb, OverlapReranker(), object(), cfg, "I want to kill myself")
    assert b.handoff_notified and b.case_id in b.text and posted[0]["case_id"] == b.case_id
    monkeypatch.setattr(handoff, "_post", lambda *a, **k: False)                   # webhook down -> do not claim notification
    c = answer(client, emb, OverlapReranker(), object(), cfg, "I want to kill myself")
    assert not c.handoff_notified and "notified" not in c.text
