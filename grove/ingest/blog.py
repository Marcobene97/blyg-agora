"""Ingest plain markdown/text/html blog archives."""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

from ..model import Doc

FM = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
HEADING = re.compile(r"^#\s+(.+)$", re.MULTILINE)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.title = ""
        self._in_title = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title = data.strip()
        elif not self._skip and data.strip():
            self.parts.append(data.strip())


def _html_to_text(html: str) -> tuple[str, str]:
    p = _Text()
    try:
        p.feed(html)
    except Exception:
        pass
    return p.title, "\n".join(p.parts)


def _parse_front_matter(raw: str) -> tuple[dict, str]:
    m = FM.match(raw)
    if not m:
        return {}, raw
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            meta[k.strip().lower()] = v.strip().strip("\"'")
    return meta, raw[m.end():]


def ingest_blog_dir(d: str | Path) -> list[Doc]:
    root = Path(d).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"blog dir not found: {root}")
    docs: list[Doc] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in (".md", ".markdown", ".txt", ".html", ".htm"):
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        title, at, text = "", "", raw
        if path.suffix.lower() in (".md", ".markdown"):
            meta, text = _parse_front_matter(raw)
            title = meta.get("title", "")
            at = meta.get("date", "")
            if not title:
                hm = HEADING.search(text)
                if hm:
                    title = hm.group(1).strip()
        elif path.suffix.lower() == ".txt":
            title = path.stem
        else:
            title, text = _html_to_text(raw)
        if not text.strip():
            continue
        docs.append(
            Doc(
                key=f"blog:{rel}",
                source="blog",
                title=title or path.stem,
                text=text.strip(),
                at=at,
                url="",
            )
        )
    return docs


def ingest_blog_dirs(dirs: list[str]) -> list[Doc]:
    docs: list[Doc] = []
    for d in dirs or []:
        docs.extend(ingest_blog_dir(d))
    return docs
