"""The demo knowledge base accepts untrusted uploads and runs an LLM-backed chat, so most of these tests are about refusing things."""
from contextlib import contextmanager
from types import SimpleNamespace as NS

import pytest

import rag.sandbox as sb
from rag.config import load_config
from rag.sandbox import Sandbox, UploadRejected

GOOD = "---\ndoc_id: parking_addendum\ntitle: Parking Addendum\nversion: 1\neffective_date: 2025-05-01\n---\n# Parking Addendum\n\n## Valet\nValet parking costs $12 and is available from 7am to 7pm.\n"


@pytest.fixture
def box(tmp_path, monkeypatch):
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    return Sandbox(upload_dir=tmp_path / "uploads")


def test_sample_corpus_is_loaded_and_indexed(box):
    docs = box.documents()
    assert len(docs) == 18 and all(d["source"] == "sample" for d in docs) and sum(d["chunks"] for d in docs) > 40
    info = box.stack_info()
    assert info["generation"] == "retrieval-only" and "credentials" in info["generation_reason"]


def test_upload_is_indexed_searchable_and_removable(box, tmp_path):
    r = box.add_upload("parking_addendum.md", GOOD)
    assert r["chunks"] >= 1 and (tmp_path / "uploads" / "parking_addendum.md").exists()
    out = box.ask("How much does valet parking cost?")
    assert any(s["doc_id"] == "parking_addendum" for s in out["sources"])
    assert box.remove("parking_addendum.md") and not box.remove("parking_addendum.md")
    assert not any(d["doc_id"] == "parking_addendum" for d in box.documents())


@pytest.mark.parametrize("name", ["../evil.md", "a/b.md", "a\\b.md", "x.pdf", "x.exe", "noextension", ".md", "", "a" * 90 + ".md", "x.md.exe", "x\x00.md", " x.md"])
def test_rejects_bad_file_names(box, name):
    with pytest.raises(UploadRejected):
        box.add_upload(name, GOOD)


@pytest.mark.parametrize("text,why", [
    ("", "empty"), ("   \n", "empty"), ("x" * (sb.MAX_BYTES + 1), "larger"), ("hello\x00world", "control"), ("a\x07b", "control"),
    ("Patient SSN 123-45-6789", "Social Security"), ("call 555-123-4567 today", "phone"), ("mail jane.roe@example.com", "email"),
    ("Patient DOB 03/04/1980", "date of birth"), ("Her MRN: A123456 is on file", "record number"),
    ("---\nversion: abc\n---\nbody", "version"), ("---\neffective_date: tomorrow\n---\nbody", "effective_date"), ("---\n: [bad\n---\nbody", "YAML"),
])
def test_rejects_bad_content(box, text, why):
    with pytest.raises(UploadRejected) as e:
        box.add_upload("x.md", text)
    assert why.lower() in str(e.value).lower()
    assert "x.md" not in {d["name"] for d in box.documents()}             # nothing half-added


def test_duplicate_doc_id_and_version_is_rejected_but_new_version_is_allowed(box):
    box.add_upload("a.md", GOOD)
    with pytest.raises(UploadRejected):
        box.add_upload("b.md", GOOD)
    box.add_upload("b.md", GOOD.replace("version: 1", "version: 2"))
    assert {"a.md", "b.md"} <= {d["name"] for d in box.documents()}


def test_upload_limit(box, monkeypatch):
    monkeypatch.setattr(sb, "MAX_DOCS", len(box.docs))
    with pytest.raises(UploadRejected):
        box.add_upload("one-too-many.md", GOOD)


def test_front_matter_cannot_smuggle_a_path_or_odd_doc_id(box):
    box.add_upload("t.md", GOOD.replace("doc_id: parking_addendum", "doc_id: ../../etc/passwd <script>"))
    ids = {d["doc_id"] for d in box.documents()}
    assert not any("/" in i or "<" in i or " " in i for i in ids)


def test_reset_restores_the_sample_files(box):
    box.add_upload("parking_addendum.md", GOOD)
    box.reset()
    assert len(box.documents()) == 18 and all(d["source"] == "sample" for d in box.documents())


# ---------------------------------------------------------------- chat
def test_chat_input_validation_and_rate_limit(box, monkeypatch):
    for bad in ("", "   ", "x" * (sb.MAX_QUESTION + 1)):
        with pytest.raises(ValueError):
            box.ask(bad)
    with pytest.raises(ValueError):
        box.ask("hello", role="admin")
    monkeypatch.setattr(sb, "CHATS_PER_MINUTE", 2)
    box.ask("parking")
    box.ask("parking")
    with pytest.raises(PermissionError):
        box.ask("parking")


def test_chat_escalates_emergencies_without_retrieving(box):
    r = box.ask("I think I'm having a heart attack")
    assert r["mode"] == "safety" and r["escalated"] and r["sources"] == []
    assert box.ask("how many mg of tylenol is safe")["mode"] == "safety"


def test_retrieval_only_answer_shows_scores_and_says_it_is_not_generated(box):
    r = box.ask("How much is parking after the first two hours?")
    assert r["mode"] in ("retrieval-only", "abstain") and r["sources"] and "no Claude credentials" in r.get("note", "")
    s = r["sources"][0]
    assert {"rank", "title", "section", "rrf", "rerank", "above_threshold", "text"} <= set(s)
    if r["mode"] == "retrieval-only":
        assert "not a generated answer" in r["text"]


def test_chat_abstains_below_the_threshold(box, monkeypatch):
    cfg = load_config()
    cfg["rerank"]["min_score"] = 0.999
    monkeypatch.setattr(sb, "load_config", lambda: cfg)
    r = box.ask("How much is parking?")
    assert r["mode"] == "abstain" and r["escalated"]


def test_chat_respects_roles(box):
    sa = box.ask("What extension is the nurse line and who do I page for red-flag symptoms?", role="support_agent")
    assert not {s["doc_id"] for s in sa["sources"]} & {"clinician_triage_protocol", "escalation_runbook"}
    cs = box.ask("What extension is the nurse line and who do I page for red-flag symptoms?", role="clinical_staff")
    assert {s["doc_id"] for s in cs["sources"]} & {"clinician_triage_protocol", "escalation_runbook"}


def test_index_goes_stale_when_hyperparameters_change_until_rebuilt(box, monkeypatch):
    cfg = load_config()
    cfg["chunking"]["child_tokens"] = 80
    monkeypatch.setattr(sb, "load_config", lambda: cfg)
    assert box.ask("parking")["stale_index"] is True
    before = sum(d["chunks"] for d in box.documents())
    box.rebuild()
    assert box.ask("parking")["stale_index"] is False and sum(d["chunks"] for d in box.documents()) > before


def _llm(text, stop="end_turn", boom=None):
    @contextmanager
    def stream(**kw):
        if boom:
            raise boom
        sent.append(kw["messages"][0]["content"])
        yield NS(text_stream=iter([text]), get_final_message=lambda: NS(stop_reason=stop, usage=NS(input_tokens=11, output_tokens=7)))
    sent = []
    client = NS(messages=NS(stream=stream), beta=NS(messages=NS(stream=lambda **kw: stream(**kw))))
    client.sent = sent
    return client


def test_claude_answer_uses_a_deidentified_question(tmp_path, monkeypatch):
    monkeypatch.setattr(sb, "llm_status", lambda: (True, "ok"))
    cfg = load_config()
    cfg["rerank"]["min_score"] = 0.0
    monkeypatch.setattr(sb, "load_config", lambda: cfg)
    llm = _llm("Parking is $4 per hour after 2 hours [1].")
    box = Sandbox(upload_dir=tmp_path, llm=llm)
    r = box.ask("My name is Jane Roe. How much is parking after the first two hours?")
    assert r["mode"] == "claude" and "[1]" in r["text"] and r["usage"]["input_tokens"] == 11
    assert "Jane Roe" not in llm.sent[0] and "<PERSON>" in llm.sent[0]


def test_claude_failures_degrade_to_retrieval_only(tmp_path, monkeypatch):
    monkeypatch.setattr(sb, "llm_status", lambda: (True, "ok"))
    cfg = load_config()
    cfg["rerank"]["min_score"] = 0.0
    monkeypatch.setattr(sb, "load_config", lambda: cfg)
    box = Sandbox(upload_dir=tmp_path, llm=_llm("x", boom=RuntimeError("network down")))
    r = box.ask("How much is parking?")
    assert r["mode"] == "retrieval-only" and "RuntimeError" in r["note"]


def test_without_presidio_the_question_is_never_sent_to_claude(tmp_path, monkeypatch, no_presidio):
    monkeypatch.setattr(sb, "llm_status", lambda: (True, "ok"))
    cfg = load_config()
    cfg["rerank"]["min_score"] = 0.0
    monkeypatch.setattr(sb, "load_config", lambda: cfg)
    llm = _llm("never used")
    box = Sandbox(upload_dir=tmp_path, llm=llm)
    r = box.ask("How much is parking?")
    assert r["mode"] == "retrieval-only" and "Presidio" in r["note"] and llm.sent == []
    assert box.stack_info()["generation"] == "retrieval-only" and not box.stack_info()["presidio"]
