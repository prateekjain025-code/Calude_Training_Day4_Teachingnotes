"""Sync step: merge telemetry, config and METRICS.md into one JSON for the UI.
source=live reads dashboard/telemetry; source=sample reads dashboard/sample; auto prefers live when it has queries.
Hyperparameters always reflect the REAL config (config.yaml + config.override.yaml), whichever data source is shown."""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from rag import tunables  # noqa: E402
from rag.config import load_config  # noqa: E402

DASH = ROOT / "dashboard"
MAX_QUERIES = 5000

# Starting-point targets (judgment calls, not benchmarks) - edit to match your SLOs.
TARGETS = {
    "recall": {"label": "Recall@k", "min": 0.90},
    "precision": {"label": "Precision@k", "min": 0.30},
    "mrr": {"label": "MRR", "min": 0.80},
    "ndcg": {"label": "NDCG@k", "min": 0.85},
    "faithfulness": {"label": "Faithfulness", "min": 0.95},
    "citation_rate": {"label": "Citation rate", "min": 0.95},
    "escalation_rate": {"label": "Escalation rate", "min": 0.05, "max": 0.20},
    "latency_p95": {"label": "p95 end-to-end latency", "max": 3000},
    "ttft_p50": {"label": "First-word latency (p50)", "max": 1200},
    "wer": {"label": "Word error rate", "max": 0.08},
    "throughput": {"label": "Throughput"},
    "gen_tps": {"label": "Generation speed"},
    "tokens_in": {"label": "Input tokens / query"},
    "chunk_size": {"label": "Chunk size"},
    "rrf": {"label": "RRF k"},
}


def read_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    rows = []
    for line in p.read_text().splitlines():
        try:
            rows.append(json.loads(line)) if line.strip() else None
        except ValueError:          # a torn/corrupt line (e.g. a partial write) must not take the dashboard down
            continue
    return rows


def _table_rows(section: str) -> list[list[str]]:
    rows = []
    for line in section.splitlines():
        if line.startswith("|") and not re.match(r"^\|[-| ]+\|$", line.strip()):
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
    return rows


def parse_metrics_md(md: Path) -> dict:
    """Scores table (## 2), recommended marker, and the recommended 6-step combination (## 4)."""
    text = md.read_text(encoding="utf-8")
    sec = re.search(r"## 2\. Scores(.*?)(?=\n## )", text, re.S)
    criteria, scores = [], {"A": [], "B": [], "C": []}
    if sec:
        for cells in _table_rows(sec.group(1)):
            if len(cells) == 4 and all(c.isdigit() for c in cells[1:]):
                criteria.append(cells[0])
                for k, v in zip("ABC", cells[1:]):
                    scores[k].append(int(v))
    rec = re.search(r"\*\*([ABC]) \(recommended\)\*\*", text)
    best = re.search(r"## 4\. Recommended combination(.*)", text, re.S)
    steps = [{"step": re.sub(r"[`*]", "", r[0]), "choice": re.sub(r"[`*]", "", r[1])} for r in _table_rows(best.group(1))
             if len(r) == 2 and re.match(r"\d\.", r[0])] if best else []
    return {"criteria": criteria, "scores": scores, "recommended": rec.group(1) if rec else None, "best": steps}


def parse_changelog(md: Path) -> list[dict]:
    """CHANGELOG.md -> [{version, date, summary, sections:[{title, items}]}], newest first as written.
    Format: '## v2 - 2026-11-28', free text lines (summary), '**Section**' headings, '- ' bullets."""
    if not md.exists():
        return []
    out, cur, sec = [], None, None
    for line in md.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^##\s+(v[\w.]+)\s*(?:[-\u2013\u2014]\s*(\d{4}-\d{2}-\d{2}))?\s*$", line)
        if m:
            cur = {"version": m.group(1), "date": m.group(2), "summary": "", "sections": []}
            out.append(cur)
            sec = None
        elif cur is None or not line.strip():
            continue
        elif re.match(r"^\*\*(.+?)\*\*\s*$", line):
            sec = {"title": re.sub(r"[*]", "", line).strip(), "items": []}
            cur["sections"].append(sec)
        elif line.lstrip().startswith(("- ", "* ")):
            (sec or cur["sections"].append({"title": "Changes", "items": []}) or cur["sections"][-1])["items"].append(
                re.sub(r"[`*]", "", line.lstrip()[2:]).strip())
            sec = sec or cur["sections"][-1]
        else:
            cur["summary"] = (cur["summary"] + " " + re.sub(r"[`*]", "", line.strip())).strip()
    return out


def load_registry() -> dict:
    """releases/registry.json is written by scripts/benchmark_versions.py (measured KPIs + hyperparameters per version)."""
    p = ROOT / "releases" / "registry.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {"versions": []}


def build(source: str = "auto") -> dict:
    live = DASH / "telemetry"
    if source == "auto":
        source = "live" if read_jsonl(live / "query_log.jsonl") else "sample"
    d = live if source == "live" else DASH / "sample"
    runs = json.loads((d / "eval_runs.json").read_text()) if (d / "eval_runs.json").exists() else []
    stats = json.loads((d / "index_stats.json").read_text()) if (d / "index_stats.json").exists() else None
    changes = read_jsonl(d / "config_changes.jsonl")
    cfg = load_config()
    md = parse_metrics_md(ROOT / "METRICS.md")
    configs = {}
    for ch in changes:                                   # cfg_id -> hyperparameter values, for the telemetry view
        configs[ch["cfg_before"]] = ch["before"]
        configs[ch["cfg_after"]] = ch["after"]
    configs.setdefault(tunables.cfg_id(cfg), tunables.snapshot(cfg))
    return {
        "source": source,
        "version": (ROOT / "VERSION").read_text().strip() if (ROOT / "VERSION").exists() else "dev",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "targets": TARGETS,
        "eval_runs": sorted(runs, key=lambda r: r["ts"]),
        "queries": read_jsonl(d / "query_log.jsonl")[-MAX_QUERIES:],
        "stack": {k: md[k] for k in ("criteria", "scores", "recommended")},
        "best": md["best"],
        "changelog": parse_changelog(ROOT / "CHANGELOG.md"),
        "registry": load_registry(),
        "index_stats": stats,
        "changes": changes,
        "configs": configs,
        "current_cfg_id": tunables.cfg_id(cfg),
        "tunables": tunables.describe(cfg),
        "retired": {"items": tunables.RETIRED, "alternative": tunables.RETIRED_ALTERNATIVE},
        "fixed": [
            {"label": "Embedding model", "value": cfg["embedding"]["model"]},
            {"label": "Reranker", "value": cfg["rerank"]["model"]},
            {"label": "Generation model", "value": cfg["generation"]["model"]},
            {"label": "Vector DB", "value": cfg["qdrant"]["url"] or "Qdrant (embedded, " + cfg["qdrant"]["path"] + ")"},
            {"label": "Collection", "value": cfg["qdrant"]["collection"]},
        ],
    }


if __name__ == "__main__":
    data = build(sys.argv[1] if len(sys.argv) > 1 else "auto")
    (DASH / "dashboard.json").write_text(json.dumps(data))
    print(f"source={data['source']} runs={len(data['eval_runs'])} queries={len(data['queries'])} "
          f"changes={len(data['changes'])} best_steps={len(data['best'])} tunables={len(data['tunables'])}")
