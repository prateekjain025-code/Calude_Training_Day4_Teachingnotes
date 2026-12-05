"""Append-only telemetry feeding the dashboard: per-query log (jsonl) and eval runs (json list)."""
import json
from pathlib import Path


def log_query(dir_: str | Path, record: dict) -> None:
    p = Path(dir_)
    p.mkdir(parents=True, exist_ok=True)
    with open(p / "query_log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def append_eval_run(dir_: str | Path, record: dict) -> None:
    p = Path(dir_)
    p.mkdir(parents=True, exist_ok=True)
    f = p / "eval_runs.json"
    runs = json.loads(f.read_text()) if f.exists() else []
    runs.append(record)
    f.write_text(json.dumps(runs, indent=1))


def write_index_stats(dir_, cfg: dict, chunks, n_docs: int, config_id: str) -> None:
    from datetime import datetime, timezone
    toks = sorted(len(c.text.split()) for c in chunks)
    p = Path(dir_)
    p.mkdir(parents=True, exist_ok=True)
    (p / "index_stats.json").write_text(json.dumps({
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "docs": n_docs, "chunks": len(chunks),
        "avg_chunk_tokens": round(sum(toks) / len(toks), 1) if toks else None,
        "p95_chunk_tokens": toks[max(0, int(0.95 * len(toks)) - 1)] if toks else None,
        "configured_chunk_tokens": cfg["chunking"]["child_tokens"],
        "configured_overlap_tokens": cfg["chunking"]["overlap_tokens"], "cfg_id": config_id}, indent=1))
