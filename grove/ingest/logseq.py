"""Ingest a Logseq graph directory (pages/ + journals/ Markdown)."""
from __future__ import annotations

import re
from pathlib import Path

from ..model import Doc

PROP = re.compile(r"^([a-zA-Z][\w-]*)::\s*(.*)$")


def _page_date(stem: str) -> str:
    m = re.match(r"^(\d{4})[_-](\d{2})[_-](\d{2})$", stem)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else ""


def ingest_logseq(graph_dir: str | Path) -> list[Doc]:
    root = Path(graph_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"logseq dir not found: {root}")
    docs: list[Doc] = []
    for sub in ("pages", "journals"):
        d = root / sub
        if not d.is_dir():
            continue
        for md in sorted(d.rglob("*.md")):
            try:
                raw = md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if not raw.strip():
                continue
            stem = md.stem
            title = stem.replace("_", " ")
            at = _page_date(stem) if sub == "journals" else ""
            body_lines: list[str] = []
            for line in raw.splitlines():
                m = PROP.match(line.strip())
                if m and m.group(1).lower() == "title":
                    title = m.group(2)
                    continue
                body_lines.append(line)
            docs.append(
                Doc(
                    key=f"logseq:{md.relative_to(root).as_posix()}",
                    source="logseq",
                    title=title,
                    text="\n".join(body_lines).strip(),
                    at=at,
                    url="",
                )
            )
    return docs
