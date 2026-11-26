"""Reading material into the library: markdown notes, a Goodreads export, a blyg."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

NOTE_EXTENSIONS = (".md", ".markdown", ".txt")
MAX_NOTE_CHARS = 20_000

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
_LOGSEQ_PROP = re.compile(r"^([A-Za-z][\w-]*)::\s*(.*)$")
_HEADING = re.compile(r"^#{1,3}\s+(.+)$", re.M)
_WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
_HASHTAG = re.compile(r"(?<![\w#&/])#([A-Za-z][\w/-]{1,40})")
_JOURNAL_DATE = re.compile(r"(\d{4})[-_](\d{2})[-_](\d{2})")


def _id(*parts: str) -> str:
    return hashlib.sha1("\x00".join(parts).encode("utf-8")).hexdigest()[:12]


def _iso_date(value: str) -> str:
    """Best-effort YYYY-MM-DD from the date formats notes and exports actually use."""
    value = (value or "").strip().strip("[]")
    m = _JOURNAL_DATE.search(value)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    for fmt in ("%Y/%m/%d", "%d/%m/%Y", "%b %d, %Y", "%B %d, %Y", "%b %dth, %Y"):
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def _split_list(value: str) -> list[str]:
    value = value.strip().strip("[]")
    return [v.strip().strip("\"'#").strip("[]") for v in re.split(r"[,\s]+(?=\S)", value) if v.strip().strip("\"'#[]")]


def _frontmatter(text: str) -> tuple[dict, str]:
    meta: dict = {}
    m = _FRONTMATTER.match(text)
    if m:
        key = None
        for line in m.group(1).splitlines():
            if line.lstrip().startswith("- ") and key:
                meta.setdefault(key, [])
                if isinstance(meta[key], list):
                    meta[key].append(line.strip()[2:].strip().strip("\"'"))
                continue
            if ":" in line:
                key, value = line.split(":", 1)
                key, value = key.strip().lower(), value.strip()
                meta[key] = value.strip("\"'") if value else []
        text = text[m.end():]
    # Logseq keeps page properties as `key:: value` lines at the top
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        p = _LOGSEQ_PROP.match(lines[i].lstrip("- ").strip())
        if not p:
            break
        meta.setdefault(p.group(1).lower(), p.group(2).strip())
        i += 1
    return meta, "\n".join(lines[i:])


def _as_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip("#") for v in value if str(v).strip()]
    return _split_list(str(value or ""))


def parse_note(path: str, text: str, modified: str = "") -> dict | None:
    """One markdown file -> note dict, or None when there is nothing worth placing."""
    meta, body = _frontmatter(text[:MAX_NOTE_CHARS])
    clean = body.strip()
    if len(clean) < 20:
        return None
    stem = urllib.parse.unquote(path.rsplit("/", 1)[-1].rsplit(".", 1)[0]).replace("___", "/")
    heading = _HEADING.search(clean)
    date = _iso_date(str(meta.get("date") or meta.get("created") or "")) or _iso_date(stem) or _iso_date(modified)
    if meta.get("title"):
        title = str(meta["title"])
    elif heading:
        title = heading.group(1)
    elif _JOURNAL_DATE.fullmatch(stem):  # a journal page: its first sentence says more than its date
        first = re.split(r"(?<=[.!?])\s", re.sub(r"^[-*\s]+", "", clean.splitlines()[0]), maxsplit=1)[0]
        title = first[:80] + ("…" if len(first) > 80 else "")
    else:
        title = stem
    title = title.strip()
    tags = {t.lower() for t in _as_list(meta.get("tags")) + _HASHTAG.findall(clean)}
    parts = [p for p in path.split("/") if p]
    folder = parts[-2] if len(parts) >= 3 else ""  # parts[0] is the folder the user picked
    return {
        "id": _id("note", path),
        "kind": "note",
        "title": title[:160],
        "text": clean,
        "date": date,
        "tags": sorted(tags),
        "links": sorted({l.strip().lower() for l in _WIKILINK.findall(clean)}),
        "folder": folder,
        "path": path,
        "source": "notes",
    }


def parse_notes(files: list[dict]) -> list[dict]:
    """files: [{path, text, modified?}] as sent by the browser."""
    notes = []
    for f in files:
        path = str(f.get("path", ""))
        if not path.lower().endswith(NOTE_EXTENSIONS) or any(p.startswith(".") for p in path.split("/")):
            continue
        note = parse_note(path, str(f.get("text", "")), str(f.get("modified", "")))
        if note:
            notes.append(note)
    return notes


def parse_goodreads(csv_text: str) -> list[dict]:
    """A Goodreads library export (or any CSV with Title/Author columns)."""
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    books = []
    for row in reader:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        title = row.get("title", "")
        if not title:
            continue
        shelf = row.get("exclusive shelf") or ("read" if row.get("date read") else "to-read")
        try:
            rating = int(row.get("my rating") or 0)
        except ValueError:
            rating = 0
        books.append({
            "id": _id("book", title.lower(), row.get("author", "").lower()),
            "kind": "book",
            "title": re.sub(r"\s*\([^)]*#\d+\)$", "", title)[:200],
            "author": row.get("author", ""),
            "shelf": shelf,
            "rating": rating,
            "date": _iso_date(row.get("date read", "")) or _iso_date(row.get("date added", "")),
            "shelves": _split_list(row.get("bookshelves", "")),
        })
    return books


def _fetch_json(url: str, timeout: float = 10.0):
    if urllib.parse.urlparse(url).scheme not in ("http", "https", "file"):
        raise ValueError("only http(s) addresses are supported")
    req = urllib.request.Request(url, headers={"User-Agent": "grove/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(5_000_000).decode("utf-8"))


def _blyg_title(text: str) -> str:
    """Blyg items have no titles; use the first line that is the author's own words."""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("![[", ">", "```")):
            continue
        line = re.sub(r"\[\[[^\]]*\]\]|[#>*_`!\[\]]", "", line).strip()
        if line:
            return line[:90] + ("…" if len(line) > 90 else "")
    return "Untitled fragment"


def fetch_blyg(origin: str, limit: int = 400) -> list[dict]:
    """Read a published blyg: manifest -> archive index -> item documents (fetched in parallel)."""
    origin = origin.strip()
    if origin.endswith("blyg.json"):
        origin = origin[: -len("blyg.json")]
    if not origin.endswith("/"):
        origin += "/"
    manifest = _fetch_json(origin + "blyg.json")
    index = _fetch_json(urllib.parse.urljoin(origin, manifest.get("items") or "items/index.json"))
    ids = [str((e if isinstance(e, dict) else {"id": e}).get("id", "")).lower() for e in index.get("items", [])]
    ids = [i for i in ids if re.fullmatch(r"[0-9a-z]{26}", i)][:limit]

    def get(item_id):
        try:
            return _fetch_json(urllib.parse.urljoin(origin, f"items/{item_id}.json"))
        except (OSError, ValueError):
            return None

    with ThreadPoolExecutor(max_workers=12) as pool:
        items = list(pool.map(get, ids))

    own = origin.rstrip("/")
    notes = []
    for item_id, item in zip(ids, items):
        if not item or item.get("withdrawn"):
            continue
        text = (item.get("content_md") or "").strip()
        if len(text) < 20:
            continue
        links, quotes = set(), []
        refs = [t for t in item.get("transclusions") or [] if isinstance(t, dict)]
        if isinstance(item.get("stub_of"), dict):
            refs.append(item["stub_of"])
        for ref in refs:
            ref_origin = str(ref.get("origin") or "").rstrip("/")
            if not ref_origin or ref_origin == own:
                if ref.get("id"):
                    links.add(str(ref["id"]).lower())
            else:
                cited = ref.get("cited") if isinstance(ref.get("cited"), dict) else {}
                quotes.append({"origin": ref_origin + "/", "source": str(cited.get("source") or "")[:80]})
        notes.append({
            "id": _id("blyg", origin, item_id),
            "kind": "note",
            "title": _blyg_title(text),
            "text": text[:MAX_NOTE_CHARS],
            "date": _iso_date(item.get("updated") or item.get("created") or ""),
            "tags": [],
            "links": sorted(links),
            "quotes": quotes,
            "folder": manifest.get("title", ""),
            "path": "",
            "url": urllib.parse.urljoin(origin, item.get("page") or f"items/{item_id}/"),
            "blyg_id": item_id,
            "origin": origin,
            "source": "blyg",
        })
    return notes


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")
