"""Load documents as Markdown + metadata. Markdown/text natively; PDF/DOCX/HTML via Docling if installed."""
import re
from datetime import date
from dataclasses import dataclass, field
from pathlib import Path

import yaml

FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)


@dataclass
class Document:
    doc_id: str
    text: str
    meta: dict = field(default_factory=dict)


def _convert(path: Path) -> str:
    if path.suffix.lower() in {".md", ".txt"}:
        return path.read_text(encoding="utf-8")
    try:
        from docling.document_converter import DocumentConverter
    except ImportError as e:
        raise RuntimeError(f"Install docling to ingest {path.suffix} files") from e
    return DocumentConverter().convert(str(path)).document.export_to_markdown()


def parse_text(stem: str, raw: str) -> Document:
    """Markdown with optional YAML front matter -> Document. Raises ValueError on malformed metadata, so a bad
    version or effective_date can never silently turn into a permissive default."""
    meta, m = {}, FRONT.match(raw)
    if m:
        try:
            meta = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError as e:
            raise ValueError("front matter is not valid YAML") from e
        if not isinstance(meta, dict):
            raise ValueError("front matter must be key: value pairs")
        raw = raw[m.end():]
    meta.setdefault("title", stem)
    meta.setdefault("version", 1)
    meta.setdefault("effective_date", "1970-01-01")
    meta.setdefault("audience", "patient")
    meta.setdefault("access_role", "support_agent")
    meta.setdefault("status", "active")
    try:
        meta["version"] = int(meta["version"])
    except (TypeError, ValueError):
        raise ValueError("version must be a whole number")
    meta["effective_date"] = str(meta["effective_date"])
    try:
        date.fromisoformat(meta["effective_date"])
    except ValueError:
        raise ValueError("effective_date must look like 2025-01-31")
    return Document(doc_id=str(meta.get("doc_id", stem)), text=raw, meta=meta)


def load_document(path: Path) -> Document:
    return parse_text(path.stem, _convert(path))


def load_dir(root: str | Path) -> list[Document]:
    exts = {".md", ".txt", ".pdf", ".docx", ".html"}
    return [load_document(p) for p in sorted(Path(root).rglob("*")) if p.suffix.lower() in exts]
