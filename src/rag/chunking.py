"""Heading-aware hierarchical chunking.
Parents = sections (full text). Children = ~N-token windows inside a section, with a context prefix.
Tables and fenced blocks are atomic. Token count uses a whitespace approximation (swap for the model tokenizer)."""
import re
import uuid
from dataclasses import dataclass

HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


@dataclass
class Chunk:
    id: str
    doc_id: str
    text: str            # child text, with context prefix (what gets embedded)
    parent_id: str
    parent_text: str     # full section (what the LLM sees)
    section_path: str
    meta: dict


def ntokens(s: str) -> int:
    return len(s.split())


def _sections(text: str):
    """Yield (path, body) per heading section."""
    stack: list[tuple[int, str]] = []
    buf: list[str] = []
    cur = ""
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
        m = None if in_fence else HEADING.match(line)
        if m:
            if "".join(buf).strip():
                yield cur, "\n".join(buf).strip()
            buf = []
            level = len(m.group(1))
            stack = [(l, t) for l, t in stack if l < level] + [(level, m.group(2).strip())]
            cur = " > ".join(t for _, t in stack)
        else:
            buf.append(line)
    if "".join(buf).strip():
        yield cur, "\n".join(buf).strip()


def _blocks(body: str) -> list[str]:
    """Split into paragraphs; tables (consecutive | lines) and fences stay whole."""
    blocks, cur, in_fence = [], [], False
    def flush():
        if cur:
            blocks.append("\n".join(cur)); cur.clear()
    for line in body.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            cur.append(line)
            if not in_fence:
                flush()
            continue
        if in_fence:
            cur.append(line); continue
        if not line.strip():
            flush(); continue
        is_tbl = line.lstrip().startswith("|")
        if cur and (cur[-1].lstrip().startswith("|")) != is_tbl:
            flush()
        cur.append(line)
    flush()
    return blocks


def chunk_document(doc_id: str, text: str, meta: dict, child_tokens=400, overlap_tokens=50) -> list[Chunk]:
    out: list[Chunk] = []
    title = meta.get("title", doc_id)
    for path, body in _sections(text):
        parent_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{doc_id}|v{meta.get('version')}|{path}"))
        prefix = f"[{title} > {path}] (effective {meta.get('effective_date')})\n" if path else f"[{title}]\n"
        groups: list[list[str]] = []
        cur, size = [], 0
        for b in _blocks(body):
            bt = ntokens(b)
            if cur and size + bt > child_tokens:
                groups.append(cur)
                # overlap: carry trailing paragraph(s) up to overlap_tokens (never tables)
                tail, t = [], 0
                for p in reversed(cur):
                    if p.lstrip().startswith("|") or t + ntokens(p) > overlap_tokens:
                        break
                    tail.insert(0, p); t += ntokens(p)
                cur, size = tail, t
            cur.append(b); size += bt
        if cur:
            groups.append(cur)
        for i, g in enumerate(groups):
            out.append(Chunk(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{doc_id}|{path}|{i}|v{meta.get('version')}")),
                doc_id=doc_id, text=prefix + "\n\n".join(g), parent_id=parent_id,
                parent_text=f"{prefix}{body}", section_path=path, meta=meta))
    return out
