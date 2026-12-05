"""Cut a restorable snapshot: releases/rag-<version>.tar.gz (no git repo here). Usage: make_release.py v2
Excludes environments, local data and anything machine- or admin-specific (config.override.yaml, uploads, handoff queue, telemetry)."""
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".venv", "qdrant_data", "__pycache__", ".pytest_cache", "releases", "handoff", "uploads", "node_modules"}
SKIP_FILES = {"config.override.yaml", "dashboard.json"}


def skip(p: Path) -> bool:
    rel = p.relative_to(ROOT)
    if any(part in SKIP_DIRS for part in rel.parts) or p.name in SKIP_FILES or p.suffix == ".pyc":
        return True
    return rel.parts[:2] == ("dashboard", "telemetry") and p.is_file()          # live telemetry is not code


def main(version: str) -> Path:
    out = ROOT / "releases" / f"rag-{version}.tar.gz"
    out.parent.mkdir(exist_ok=True)
    with tarfile.open(out, "w:gz") as t:
        for p in sorted(ROOT.rglob("*")):
            if not skip(p):
                t.add(p, arcname=str(p.relative_to(ROOT)), recursive=False)
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].startswith("v"):
        sys.exit("usage: make_release.py v2")
    print(main(sys.argv[1]))
