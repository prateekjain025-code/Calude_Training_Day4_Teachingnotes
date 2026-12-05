"""Benchmark every released snapshot (releases/rag-v*.tar.gz) with ITS OWN code on the SAME corpus and golden set, then write
releases/registry.json (hyperparameters + KPIs per version, paired comparison with the previous version) for the dashboard.

    python scripts/benchmark_versions.py            # offline stack
    python scripts/benchmark_versions.py --stack real
Each snapshot runs in a subprocess so module caches never mix versions. The benchmark script itself is always the current one."""
import argparse
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))
sys.path.insert(0, str(ROOT / "scripts"))
import benchmark as B  # noqa: E402
from build_dashboard_data import parse_changelog  # noqa: E402


def vnum(p: Path) -> int:
    return int(re.search(r"rag-v(\d+)", p.name).group(1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stack", choices=["offline", "real"], default="offline")
    a = ap.parse_args()
    corpus, golden_path = ROOT / "data" / "sample_corpus", ROOT / "eval" / "golden.jsonl"
    golden = B.load_golden(golden_path)
    dates = {c["version"]: c["date"] for c in parse_changelog(ROOT / "CHANGELOG.md")}
    snaps = sorted((ROOT / "releases").glob("rag-v*.tar.gz"), key=vnum)
    (ROOT / "releases" / "benchmarks").mkdir(exist_ok=True)
    versions, prev_rows, stack = [], None, None
    for snap in snaps:
        ver = f"v{vnum(snap)}"
        with tempfile.TemporaryDirectory() as tmp:
            with tarfile.open(snap) as t:
                t.extractall(tmp, filter="data")                      # refuses absolute paths, '..' and special files
            out = Path(tmp) / "result.json"
            r = subprocess.run([sys.executable, str(ROOT / "eval" / "benchmark.py"), "--src", tmp, "--corpus", str(corpus),
                                "--golden", str(golden_path), "--stack", a.stack, "--out", str(out)], capture_output=True, text=True, cwd=tmp)
            if r.returncode != 0 or not out.exists():
                sys.exit(f"{ver}: benchmark failed\n{r.stdout[-500:]}\n{r.stderr[-1500:]}")
            res = json.loads(out.read_text())
        stack = res["meta"]["stack"]
        (ROOT / "releases" / "benchmarks" / f"{ver}.json").write_text(json.dumps(res["rows"]))
        entry = {"version": ver, "date": dates.get(ver) or datetime.fromtimestamp(snap.stat().st_mtime, timezone.utc).date().isoformat(),
                 "snapshot": f"releases/{snap.name}", "hyperparameters": res["hyperparameters"], "kpis": res["kpis"], "index": res["index"]}
        entry["kpis"]["all"].update(chunks=res["index"]["chunks"], avg_chunk_tokens=res["index"]["avg_chunk_tokens"])
        if prev_rows is not None:
            entry["compare_prev"] = {"from": versions[-1]["version"], "metrics": B.compare(prev_rows, res["rows"])}
        prev_rows = res["rows"]
        versions.append(entry)
        k = res["kpis"]["all"]
        print(f"{ver}: recall={k['recall']:.3f} mrr={k['mrr']:.3f} ndcg={k['ndcg']:.3f} chunks={res['index']['chunks']}")
    ans = sum(1 for g in golden if g["expect"])
    registry = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "stack": {**stack, "note": ("Offline stack: exercises pipeline logic, filters, chunking and fusion; absolute scores and "
                                            "the abstention threshold do not transfer to BGE-M3 or a cross-encoder.") if a.stack == "offline" else ""},
                "golden": {"n": len(golden), "answerable": ans, "unanswerable": len(golden) - ans,
                           "dev": sum(g["split"] == "dev" for g in golden), "test": sum(g["split"] == "test" for g in golden), "sha": B.sha([golden_path])},
                "corpus": {"docs": len(B.corpus_files(corpus)), "sha": B.sha(B.corpus_files(corpus))}, "versions": versions}
    (ROOT / "releases" / "registry.json").write_text(json.dumps(registry, indent=1))
    print(f"wrote releases/registry.json ({len(versions)} versions)")


if __name__ == "__main__":
    main()
