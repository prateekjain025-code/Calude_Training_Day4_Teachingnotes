"""Admin-editable hyperparameters: schema, validation, override file, and an audit trail of changes.
Values are written to config.override.yaml (merged over config.yaml by load_config); every change is
appended to <telemetry>/config_changes.jsonl with before/after snapshots."""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .config import OVERRIDE_PATH, ROOT, load_config

TUNABLES = [
    dict(key="retrieval.top_k_retrieve", label="Top-k retrieve", type="int", min=5, max=200, step=5, group="Retrieval",
         help="Candidates pulled from EACH of dense and sparse search; the fused list is cut to the same size before reranking."),
    dict(key="retrieval.top_k_final", label="Top-k final", type="int", min=1, max=20, step=1, group="Retrieval",
         help="Distinct sections kept after reranking and passed to Claude (one chunk per section). More context raises recall and input tokens."),
    dict(key="retrieval.rrf_k", label="RRF k", type="int", min=1, max=200, step=1, group="Retrieval",
         help="Reciprocal Rank Fusion constant: score = 1/(k+rank). Lower favours top ranks, higher flattens."),
    dict(key="retrieval.dense_weight", label="RRF dense weight", type="float", min=0.0, max=5.0, step=0.25, group="Retrieval",
         help="Weight of the embedding (dense) branch when fusing. Raise it relative to the sparse weight if meaning matters more than exact words."),
    dict(key="retrieval.sparse_weight", label="RRF sparse weight", type="float", min=0.0, max=5.0, step=0.25, group="Retrieval",
         help="Weight of the lexical (sparse) branch when fusing. Raise it if exact terms, numbers and codes matter more."),
    dict(key="retrieval.hnsw_ef", label="HNSW ef (search)", type="int", min=16, max=512, step=16, group="Retrieval",
         help="Search-time breadth of the vector index. Higher is more accurate and slower."),
    dict(key="rerank.min_score", label="Rerank min score", type="float", min=0.0, max=1.0, step=0.05, group="Retrieval",
         help="Below this top rerank score the agent declines and escalates instead of answering."),
    dict(key="chunking.child_tokens", label="Chunk size (tokens)", type="int", min=100, max=1000, step=50, group="Chunking",
         help="Target tokens per child chunk.", reindex=True),
    dict(key="chunking.overlap_tokens", label="Chunk overlap (tokens)", type="int", min=0, max=200, step=10, group="Chunking",
         help="Trailing paragraphs carried into the next chunk (never tables).", reindex=True),
    dict(key="generation.effort", label="Effort", type="enum", options=["low", "medium", "high", "xhigh", "max"], group="Generation",
         help="Claude thinking depth. Lower effort cuts first-word latency and tokens; higher helps hard questions."),
    dict(key="generation.max_tokens", label="Max output tokens", type="int", min=256, max=16000, step=256, group="Generation",
         help="Hard cap on answer length."),
    dict(key="generation.refusal_fallback", label="Refusal fallback", type="bool", group="Generation",
         help="Re-run on a fallback model if a safety classifier declines (server-side fallbacks, beta)."),
    dict(key="privacy.deidentify", label="De-identify before indexing", type="bool", group="Privacy",
         help="Scrub PHI from documents at ingestion.", reindex=True),
]
BY_KEY = {t["key"]: t for t in TUNABLES}

# Shown read-only: these used to be hyperparameters but the Claude API no longer accepts them.
RETIRED = [
    dict(key="temperature", note="Rejected (HTTP 400) by the Claude API on every model since 2026-10-21."),
    dict(key="top_p", note="Rejected (HTTP 400) by the Claude API on every model since 2026-10-21."),
    dict(key="top_k (sampling)", note="Rejected (HTTP 400) by the Claude API. Not the same as retrieval top-k above."),
]
RETIRED_ALTERNATIVE = "Use Effort and Max output tokens to shape answers; wording is controlled by the system prompt in generate.py."


def get_path(cfg: dict, key: str):
    cur = cfg
    for part in key.split("."):
        cur = cur[part]
    return cur


def set_path(cfg: dict, key: str, value) -> None:
    parts = key.split(".")
    cur = cfg
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


def snapshot(cfg: dict) -> dict:
    return {t["key"]: get_path(cfg, t["key"]) for t in TUNABLES}


def cfg_id(cfg_or_snapshot: dict) -> str:
    snap = cfg_or_snapshot if all("." in k for k in cfg_or_snapshot) else snapshot(cfg_or_snapshot)
    blob = json.dumps({k: snap[k] for k in sorted(snap)}, sort_keys=True)
    return "cfg-" + hashlib.sha1(blob.encode()).hexdigest()[:6]


def coerce(spec: dict, value):
    """Return (value, error)."""
    t = spec["type"]
    if t == "bool":
        return (value, None) if isinstance(value, bool) else (None, "must be true or false")
    if t == "enum":
        return (value, None) if value in spec["options"] else (None, f"must be one of {spec['options']}")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "must be a number"
    if t == "int":
        if value != int(value):
            return None, "must be a whole number"
        value = int(value)
    else:
        value = float(value)
    if not (spec["min"] <= value <= spec["max"]):
        return None, f"must be between {spec['min']} and {spec['max']}"
    return value, None


def validate(changes: dict, current: dict) -> tuple[dict, dict]:
    """Validate proposed {key: value}. Returns (clean, errors); also checks cross-field rules on the merged result."""
    clean, errors = {}, {}
    for k, v in changes.items():
        spec = BY_KEY.get(k)
        if spec is None:
            errors[k] = "unknown or read-only setting"
            continue
        cv, err = coerce(spec, v)
        if err:
            errors[k] = err
        else:
            clean[k] = cv
    merged = {**snapshot(current), **clean}
    if merged["retrieval.top_k_final"] > merged["retrieval.top_k_retrieve"]:
        errors.setdefault("retrieval.top_k_final", "must not exceed Top-k retrieve")
    if merged["chunking.overlap_tokens"] >= merged["chunking.child_tokens"]:
        errors.setdefault("chunking.overlap_tokens", "must be smaller than chunk size")
    return clean, errors


def describe(cfg: dict | None = None) -> list[dict]:
    """Schema + current/default values for the UI."""
    cur = cfg or load_config()
    base = load_config(overrides=False)
    out = []
    for t in TUNABLES:
        v, d = get_path(cur, t["key"]), get_path(base, t["key"])
        out.append({**t, "value": v, "default": d, "overridden": v != d})
    return out


def _read_override() -> dict:
    return (yaml.safe_load(OVERRIDE_PATH.read_text()) or {}) if OVERRIDE_PATH.exists() else {}


def apply_changes(changes: dict, note: str = "", actor: str = "admin", reset: bool = False,
                  telemetry_dir: str | Path | None = None) -> dict:
    """Validate and persist. Returns {ok, errors, changed, reindex, cfg_id}. Raises nothing on bad input."""
    before_cfg = load_config()
    before = snapshot(before_cfg)
    base = load_config(overrides=False)
    if reset:
        clean, errors = snapshot(base), {}
    else:
        clean, errors = validate(changes, before_cfg)
    if errors:
        return {"ok": False, "errors": errors}
    override = {} if reset else _read_override()
    for k, v in clean.items():
        if v == get_path(base, k):               # keep the override file minimal: drop values equal to the default
            _pop(override, k)
        else:
            set_path(override, k, v)
    tmp = OVERRIDE_PATH.with_suffix(".tmp")
    if override:
        tmp.write_text("# Written by the admin dashboard. Delete this file to return to config.yaml defaults.\n"
                       + yaml.safe_dump(override, sort_keys=True))
        os.replace(tmp, OVERRIDE_PATH)
    elif OVERRIDE_PATH.exists():
        OVERRIDE_PATH.unlink()
    after = snapshot(load_config())
    diff = {k: [before[k], after[k]] for k in after if before[k] != after[k]}
    if diff:
        tdir = Path(telemetry_dir or load_config()["telemetry"]["path"])
        if not tdir.is_absolute():
            tdir = ROOT / tdir
        tdir.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "actor": actor[:60] or "admin",
               "note": note[:300], "changes": diff, "before": before, "after": after,
               "cfg_before": cfg_id(before), "cfg_after": cfg_id(after)}
        with open(tdir / "config_changes.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    return {"ok": True, "changed": diff, "cfg_id": cfg_id(after),
            "reindex": sorted(k for k in diff if BY_KEY[k].get("reindex"))}


def _pop(d: dict, key: str) -> None:
    parts = key.split(".")
    stack, cur = [], d
    for p in parts[:-1]:
        if p not in cur:
            return
        stack.append((cur, p))
        cur = cur[p]
    cur.pop(parts[-1], None)
    for parent, p in reversed(stack):            # prune empty sections
        if not parent[p]:
            del parent[p]
