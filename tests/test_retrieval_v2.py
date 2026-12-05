"""Retrieval invariants and a regression gate on the offline stack (pipeline logic transfers to the real stack; absolute
scores do not, so the floors below guard against regressions, not against production quality)."""
import sys
from pathlib import Path

import pytest
from qdrant_client import QdrantClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import benchmark as B  # noqa: E402

from rag.chunking import chunk_document  # noqa: E402
from rag.config import load_config  # noqa: E402
from rag.embeddings import FakeEmbedder  # noqa: E402
from rag.generate import triage  # noqa: E402
from rag.ingest.loader import load_dir, parse_text  # noqa: E402
from rag.pipeline import retrieve_context  # noqa: E402
from rag.rerank import OverlapReranker  # noqa: E402
from rag.retrieve import hybrid_search  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CORPUS, GOLDEN = ROOT / "data" / "sample_corpus", ROOT / "eval" / "golden.jsonl"


@pytest.fixture(scope="module")
def bench():
    cfg = load_config(overrides=False)
    return B.run_benchmark(cfg, CORPUS, B.load_golden(GOLDEN), FakeEmbedder(), OverlapReranker())


def test_every_golden_label_matches_the_corpus():
    v = B.validate_golden(B.load_golden(GOLDEN), CORPUS)
    assert v["problems"] == []


def test_golden_set_is_big_and_stratified_enough_to_tune_on():
    g = B.load_golden(GOLDEN)
    cats = {c: sum(1 for x in g if x["category"] == c) for c in B.CATEGORIES}
    assert len(g) >= 120 and all(n >= 4 for n in cats.values()), cats
    assert {x["split"] for x in g} == {"dev", "test"} and 0.3 <= sum(x["split"] == "test" for x in g) / len(g) <= 0.5
    assert {x["role"] for x in g} == {"support_agent", "clinical_staff"}


def test_no_restricted_or_superseded_document_ever_leaks(bench):
    assert bench["kpis"]["all"]["leaks"] == 0
    assert all(r["leaks"] == 0 for r in bench["rows"])


def test_regression_floors(bench):
    k = bench["kpis"]
    assert k["all"]["recall"] >= 0.65 and k["all"]["mrr"] >= 0.47 and k["all"]["ndcg"] >= 0.50
    assert k["test"]["recall"] >= 0.68          # the frozen split
    assert k["by_category"]["lookup"]["recall"] >= 0.85


def test_clinical_staff_can_read_patient_documents_but_support_agent_cannot_read_clinician_ones():
    cfg = load_config(overrides=False)
    cfg = B.prepare_cfg(cfg)
    emb, rr = FakeEmbedder(), OverlapReranker()
    client = B.build_index(cfg, CORPUS, emb)
    vis = cfg["access"]["role_visibility"]
    pool = lambda role, q: {h["doc_id"] for h in hybrid_search(client, "bench", emb, q, role, top_k=50, visibility=vis)}   # noqa: E731
    assert "appointments_policy" in pool("clinical_staff", "How late can I cancel without a fee?")     # visibility, not ranking
    assert "appointments_policy" in pool("support_agent", "How late can I cancel without a fee?")
    assert {"clinician_triage_protocol", "escalation_runbook"} <= pool("clinical_staff", "nurse line extension on-call page")
    assert not pool("support_agent", "nurse line extension on-call page") & {"clinician_triage_protocol", "escalation_runbook"}
    sa = retrieve_context(client, emb, rr, cfg, "What extension is the nurse line and who do I page?", "support_agent")
    assert not {h["doc_id"] for h in sa} & {"clinician_triage_protocol", "escalation_runbook"}
    unknown = retrieve_context(client, emb, rr, cfg, "nurse line extension", "intern")       # unknown role: own docs + public only
    assert unknown == []


def test_top_k_final_counts_distinct_sections_not_chunks():
    cfg = B.prepare_cfg(load_config(overrides=False))
    cfg["chunking"].update(child_tokens=60, overlap_tokens=0)          # force several chunks per long section
    emb, rr = FakeEmbedder(), OverlapReranker()
    client = B.build_index(cfg, CORPUS, emb)
    top = retrieve_context(client, emb, rr, cfg, "grievance acknowledged resolved patient advocate privacy rights", "support_agent")
    assert len(top) == cfg["retrieval"]["top_k_final"]
    assert len({h["parent_id"] for h in top}) == len(top)


def test_parent_id_is_version_specific():
    a = chunk_document("p", "# P\n\n## S\ntext", {"version": 1, "title": "P"})[0]
    b = chunk_document("p", "# P\n\n## S\ntext", {"version": 2, "title": "P"})[0]
    assert a.parent_id != b.parent_id


def test_rrf_weights_change_the_fused_scores():
    cfg = B.prepare_cfg(load_config(overrides=False))
    emb = FakeEmbedder()
    client = B.build_index(cfg, CORPUS, emb)
    args = (client, "bench", emb, "late cancellation fee", "support_agent")
    even = hybrid_search(*args, dense_weight=1.0, sparse_weight=1.0)
    skew = hybrid_search(*args, dense_weight=3.0, sparse_weight=1.0)
    assert even[0]["rrf"] != skew[0]["rrf"]


def test_chunk_size_now_matters_on_the_sample_corpus():
    docs = load_dir(CORPUS)
    n = {size: sum(len(chunk_document(d.doc_id, d.text, d.meta, size, 0)) for d in docs) for size in (60, 150, 600)}
    assert n[60] > n[150] > n[600] - 1 and n[60] > n[600]


def test_v2_default_chunking_is_the_tuned_value():
    cfg = load_config(overrides=False)
    assert (cfg["chunking"]["child_tokens"], cfg["chunking"]["overlap_tokens"]) == (150, 25)


@pytest.mark.parametrize("raw", ["---\nversion: abc\n---\nx", "---\neffective_date: not-a-date\n---\nx", "---\n: [unclosed\n---\nx", "---\n- a\n- b\n---\nx"])
def test_loader_rejects_malformed_metadata(raw):
    with pytest.raises(ValueError):
        parse_text("doc", raw)


def test_loader_defaults_are_strict_not_permissive_where_it_matters():
    d = parse_text("doc", "# T\n\nbody")
    assert d.meta["access_role"] == "support_agent" and d.meta["version"] == 1 and d.meta["status"] == "active"


def test_administrative_pharmacy_questions_are_not_treated_as_clinical():
    assert triage("How do I request a prescription refill?") is None
    assert triage("How do I transfer my prescription to another pharmacy?") is None
    assert triage("Can I take my refill with alcohol?") is not None           # a real medication question still escalates
    assert triage("What is the maximum dose of the medicine I picked up at the pharmacy?") is not None


def test_benchmark_metrics_are_computed_sensibly():
    rows_a = [{"id": "1", "answerable": True, "hit": 1, "rr": 1.0, "ndcg": 1.0, "precision": 0.2, "abstained": False},
              {"id": "2", "answerable": True, "hit": 0, "rr": 0.0, "ndcg": 0.0, "precision": 0.0, "abstained": True},
              {"id": "3", "answerable": False, "hit": 0, "rr": 0.0, "ndcg": None, "precision": 0.0, "abstained": True}]
    assert B.utility(rows_a[0]) == 1.0
    assert B.utility(rows_a[1]) == 0.0
    assert B.utility({**rows_a[0], "abstained": True}) == 0.0       # abstaining on an answerable question earns nothing
    assert B.utility(rows_a[2]) == 1.0
    rows_b = [dict(r) for r in rows_a]
    rows_b[1].update(hit=1, rr=0.5, ndcg=0.63, abstained=False)
    c = B.compare(rows_a, rows_b, n_boot=200)
    assert c["recall"]["delta"] == pytest.approx(0.5) and c["abstain_acc"]["delta"] == 0


def test_stale_and_future_versions_are_excluded_at_query_time_even_without_mark_superseded(monkeypatch):
    """Query-time guard alone (index-time marking disabled): payment_plans v1 (stale) and v3 (future-dated) must not surface."""
    import rag.pipeline as P
    monkeypatch.setattr(P, "mark_superseded", lambda docs, today=None: docs)
    cfg = B.prepare_cfg(load_config(overrides=False))
    emb, rr = FakeEmbedder(), OverlapReranker()
    client = B.build_index(cfg, CORPUS, emb)
    for q in ("What balance qualifies for a payment plan?", "How many months can a payment plan last?",
              "How long is the grace period after a missed payment?"):
        hits = [h for h in retrieve_context(client, emb, rr, cfg, q, "support_agent") if h["doc_id"] == "payment_plans"]
        assert hits and {h["version"] for h in hits} == {2}, (q, [h["version"] for h in hits])


def test_future_dated_version_is_never_a_golden_target():
    g = [x for x in B.load_golden(GOLDEN) if x["category"] == "version" and x["expect"][0]["doc_id"] == "payment_plans"]
    assert len(g) >= 10 and all({m["version"] for m in x["must_not"]} == {1, 3} for x in g)
