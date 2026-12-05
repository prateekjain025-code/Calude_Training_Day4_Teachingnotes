"""triage -> hybrid retrieve -> rerank -> low-confidence gate -> parent expansion -> generate."""
import hashlib
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from . import generate as gen
from .chunking import chunk_document
from .embeddings import Embedder
from .handoff import request_handoff
from .ingest.deid import DeidentificationUnavailable, deidentify
from .ingest.loader import Document
from .rerank import Reranker, rerank
from .telemetry import log_query, write_index_stats
from .tunables import cfg_id
from .retrieve import expand_to_parents, hybrid_search
from .store import ensure_collection, upsert_chunks


@dataclass
class Answer:
    text: str
    escalated: bool = False
    sources: list[dict] = field(default_factory=list)
    outcome: str = "answered"            # answered | escalated_safety | escalated_low_confidence
    top_rerank: float | None = None
    top_rrf: float | None = None
    retrieval_ms: float | None = None
    rerank_ms: float | None = None
    ttft_ms: float | None = None
    gen_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    case_id: str | None = None
    handoff_notified: bool = False


def mark_superseded(docs: list[Document], today: str | None = None) -> list[Document]:
    """Per doc_id, the newest already-effective version stays active; older effective versions become 'superseded' so
    retrieval can never surface them (not even when no newer chunk happens to be in the top-k). Future-dated versions
    are left alone and excluded at query time by the effective_ts filter. Re-ingest when an effective date passes."""
    today = today or date.today().isoformat()
    by: dict[str, list[Document]] = defaultdict(list)
    for d in docs:
        by[d.doc_id].append(d)
    out = []
    for ds in by.values():
        eff = [d for d in ds if d.meta["effective_date"] <= today]
        newest = max((int(d.meta["version"]) for d in eff), default=None)
        eff_ids = {id(d) for d in eff}
        for d in ds:
            meta = dict(d.meta)
            if id(d) in eff_ids and int(meta["version"]) != newest:
                meta["status"] = "superseded"
            out.append(Document(d.doc_id, d.text, meta))
    return out


def index_documents(client, embedder: Embedder, cfg: dict, docs: list[Document], recreate=True, stats_dir=None) -> int:
    name = cfg["qdrant"]["collection"]
    ensure_collection(client, name, embedder.dense_dim, recreate=recreate)
    chunks = []
    fb = cfg["privacy"].get("allow_regex_fallback", False)
    for d in mark_superseded(docs):
        text = deidentify(d.text, fb) if cfg["privacy"]["deidentify"] else d.text
        chunks += chunk_document(d.doc_id, text, d.meta, **cfg["chunking"])
    if chunks:
        dense, sparse = embedder.embed([c.text for c in chunks])
        upsert_chunks(client, name, chunks, dense, sparse)
    if stats_dir:
        write_index_stats(stats_dir, cfg, chunks, len(docs), cfg_id(cfg))
    return len(chunks)


def retrieve_context(client, embedder, reranker: Reranker, cfg, question, role="support_agent", audience=None):
    r = cfg["retrieval"]
    t0 = time.perf_counter()
    hits = hybrid_search(client, cfg["qdrant"]["collection"], embedder, question, role, audience,
                         r["top_k_retrieve"], r.get("rrf_k", 60), r.get("hnsw_ef", 128),
                         r.get("dense_weight", 1.0), r.get("sparse_weight", 1.0), cfg.get("access", {}).get("role_visibility"))
    t1 = time.perf_counter()
    ranked, seen, top = rerank(reranker, question, hits, len(hits)), set(), []
    for h in ranked:                       # one chunk per section: several chunks of one section must not fill the top-k
        if h["parent_id"] not in seen:
            seen.add(h["parent_id"])
            top.append(h)
            if len(top) == r["top_k_final"]:
                break
    retrieve_context.last = {"retrieval_ms": (t1 - t0) * 1000, "rerank_ms": (time.perf_counter() - t1) * 1000,
                             "top_rrf": max((h["rrf"] for h in hits), default=None)}
    return top


def _citations_valid(text: str, n_sources: int) -> bool:
    nums = [int(n) for n in re.findall(r"\[(\d+)\]", text)]
    return bool(nums) and all(1 <= n <= n_sources for n in nums)


def _sum(a, b):
    return b if a is None else a if b is None else a + b


def _generate_grounded(llm, cfg, question, ctx) -> tuple[gen.GenResult, bool]:
    """Generate, and retry once with a citation reminder if the answer is uncited, mis-cited, or truncated.
    Returns (result with usage summed over attempts, grounded)."""
    g = gen.generate(llm, cfg["generation"], question, ctx)
    ok = lambda r: not r.truncated and _citations_valid(r.text, len(ctx))      # noqa: E731
    if g.refused or ok(g):
        return g, not g.refused
    g2 = gen.generate(llm, cfg["generation"], question, ctx, reminder=True)
    g2.ttft_ms, g2.gen_ms = g.ttft_ms, g.gen_ms + g2.gen_ms
    g2.input_tokens, g2.output_tokens = _sum(g.input_tokens, g2.input_tokens), _sum(g.output_tokens, g2.output_tokens)
    return g2, ok(g2) and not g2.refused


def _answer(client, embedder, reranker, llm, cfg, question, role, audience) -> Answer:
    if (msg := gen.triage(question)):
        return Answer(msg, escalated=True, outcome="escalated_safety")
    top = retrieve_context(client, embedder, reranker, cfg, question, role, audience)
    t = retrieve_context.last
    best = top[0]["rerank"] if top else None
    base = dict(top_rerank=best, top_rrf=t["top_rrf"], retrieval_ms=t["retrieval_ms"], rerank_ms=t["rerank_ms"])
    if best is None or best < cfg["rerank"]["min_score"]:
        return Answer(gen.NO_ANSWER, escalated=True, outcome="escalated_low_confidence", **base)
    ctx = expand_to_parents(top)
    llm_question = question
    if cfg["privacy"].get("deidentify_for_llm", True):      # raises DeidentificationUnavailable rather than send raw text
        llm_question = deidentify(question, cfg["privacy"].get("allow_regex_fallback", False))
    g, grounded = _generate_grounded(llm, cfg, llm_question, ctx)
    usage = dict(ttft_ms=g.ttft_ms, gen_ms=g.gen_ms, input_tokens=g.input_tokens, output_tokens=g.output_tokens, **base)
    if g.refused:
        return Answer(g.text, escalated=True, outcome="escalated_safety", **usage)
    if not grounded:
        return Answer(gen.UNGROUNDED, escalated=True, outcome="escalated_ungrounded", **usage)
    return Answer(g.text, sources=ctx, **usage)


def _loggable(question: str) -> str | None:
    """De-identified question text, or None when Presidio is unavailable. The regex fallback is never trusted for logs."""
    try:
        return deidentify(question, allow_fallback=False)
    except DeidentificationUnavailable:
        return None


def answer(client, embedder, reranker, llm, cfg, question, role="support_agent", audience=None) -> Answer:
    t0 = time.perf_counter()
    a = _answer(client, embedder, reranker, llm, cfg, question, role, audience)
    safe_q = _loggable(question)
    if a.escalated:
        h = request_handoff(cfg, a.outcome, "urgent" if a.outcome == "escalated_safety" else "normal", safe_q, cfg_id(cfg))
        a.case_id, a.handoff_notified = h["case_id"], h["notified"]
        if h["notified"]:
            a.text += gen.HANDOFF_NOTIFIED.format(case_id=h["case_id"])
    tcfg = cfg.get("telemetry", {})
    if tcfg.get("enabled"):
        log_query(tcfg["path"], {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "question": safe_q,                                   # None when it cannot be de-identified: never log raw text
            "question_sha256": hashlib.sha256(question.encode()).hexdigest()[:16], "question_chars": len(question),
            "outcome": a.outcome,
            "latency_ms": round((time.perf_counter() - t0) * 1000),
            "cfg_id": cfg_id(cfg),
            "top_rerank": None if a.top_rerank is None else round(a.top_rerank, 3),
            "top_rrf": None if a.top_rrf is None else round(a.top_rrf, 5),
            "retrieval_ms": None if a.retrieval_ms is None else round(a.retrieval_ms),
            "rerank_ms": None if a.rerank_ms is None else round(a.rerank_ms),
            "ttft_ms": None if a.ttft_ms is None else round(a.ttft_ms),
            "gen_ms": None if a.gen_ms is None else round(a.gen_ms),
            "input_tokens": a.input_tokens, "output_tokens": a.output_tokens,
            "citations_valid": True if a.outcome == "answered" else None,
            "case_id": a.case_id, "handoff_notified": a.handoff_notified,
            "docs": sorted({s["doc_id"] for s in a.sources}),
        })
    return a
