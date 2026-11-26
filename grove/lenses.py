"""Lenses: derived views over (tree, docs, books) that answer the four questions.

- gaps      : quoted-not-written, dangling inline refs, thin branches, stale docs
- reading   : books grafted onto branches + shelf coverage
- oracle    : cross-links between docs (possible blind-spot hints) — heuristic, no LLM
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone

from .model import Book, Doc, shelf_list
from .tree import Tree, UNSORTED

TRANSCLUSION_RE = re.compile(r"!\[\[([a-z0-9]{26})(?:\s*\|\s*([^\]]*))?\]\]", re.IGNORECASE)
INLINE_REF_RE = re.compile(r"(?<!\!)\[\[([a-z0-9]{26})(?:\s*\|\s*([^\]]*))?\]\]", re.IGNORECASE)


def _parse_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def gaps(tree: Tree, docs: list[Doc], stale_days: int = 45) -> dict:
    """Where is the corpus pointing that I haven't written? (question 2)."""
    by_id = {d.blyg_id: d for d in docs if d.blyg_id}
    quoted: Counter[str] = Counter()
    inlined: Counter[str] = Counter()
    for d in docs:
        quoted.update(m.group(1).lower() for m in TRANSCLUSION_RE.finditer(d.text or ""))
        inlined.update(m.group(1).lower() for m in INLINE_REF_RE.finditer(d.text or ""))

    dangling = sorted(
        (i for i in (quoted | inlined) if i not in by_id),
        key=lambda i: -((quoted + inlined)[i]),
    )
    quoted_not_written = [
        {"id": i, "times": quoted[i], "resolved": False, "hint": "quoted here but never written (stub me)"}
        for i in dangling
        if quoted[i] > 0
    ][:25]
    linked_not_written = [
        {"id": i, "times": inlined[i], "resolved": False, "hint": "referenced but never written"}
        for i in dangling
        if quoted[i] == 0 and inlined[i] > 0
    ][:25]

    # thin branches: fewer than 2 docs of their own
    thin: list[dict] = []
    cutoff = None
    now = datetime.now(timezone.utc)
    for path in tree.all_paths():
        if path == "root":
            continue
        node = tree.find(path)
        own = sum(1 for d in docs if (d.path or UNSORTED) == path)
        if node and node.children == [] and own < 2 and path != UNSORTED:
            thin.append({"path": path, "docs": own, "hint": "leaf with <2 docs — write or prune"})

    # stale docs
    stale: list[dict] = []
    for d in docs:
        dt = _parse_at(d.at)
        if dt is None:
            continue
        age = (now - dt).days
        if age > stale_days:
            stale.append({"key": d.key, "path": d.path, "at": d.at, "age_days": age})
    stale.sort(key=lambda x: -x["age_days"])
    stale = stale[:25]

    return {
        "quoted_not_written": quoted_not_written,
        "linked_not_written": linked_not_written,
        "thin_branches": sorted(thin, key=lambda x: x["docs"]),
        "stale_docs": stale,
        "counts": {
            "docs": len(docs),
            "distinct_ids_quoted": len(quoted),
            "dangling_refs": len(dangling),
            "thin_branches": len(thin),
            "stale": len(stale),
        },
    }


def reading(tree: Tree, books: list[Book]) -> dict:
    """Goodreads list grafted onto branches (question 3)."""
    by_path: dict[str, list[Book]] = {}
    for b in books:
        by_path.setdefault(b.path or UNSORTED, []).append(b)
    shelves_used = Counter(s for b in books for s in shelf_list(b.shelves) if s and s != "to-read")
    branches = []
    for path in tree.all_paths():
        bs = by_path.get(path, [])
        if not bs:
            continue
        rated = [b for b in bs if (b.rating or 0) >= 4]
        branches.append(
            {
                "path": path,
                "books": [{"title": b.title, "author": b.author, "rating": b.rating, "shelves": shelf_list(b.shelves)} for b in bs],
                "suggest_next": "high ratings here — read more in this vein"
                if len(rated) >= 2
                else "",
            }
        )
    unassigned = [{"title": b.title, "author": b.author, "rating": b.rating} for b in by_path.get(UNSORTED, [])]
    return {
        "branches": sorted(branches, key=lambda x: -len(x["books"])),
        "unassigned": unassigned,
        "top_shelves": [{"shelf": s, "n": n} for s, n in shelves_used.most_common(12)],
        "counts": {"books": len(books), "assigned": len(books) - len(unassigned)},
    }


def oracle(tree: Tree, docs: list[Doc]) -> dict:
    """Heuristic blind-spot hints (question 2, no LLM): shared rare tokens across branches."""
    docs_by_path: dict[str, list[Doc]] = {}
    for d in docs:
        docs_by_path.setdefault(d.path or UNSORTED, []).append(d)

    tokens_per_doc: list[tuple[Doc, set[str]]] = []
    for d in docs:
        words = re.findall(r"[a-z]{5,}", (d.text or "").lower())
        tokens_per_doc.append((d, set(words)))

    df: Counter[str] = Counter()
    for _, toks in tokens_per_doc:
        df.update(toks)

    rare = {t for t, n in df.items() if 2 <= n <= 4}

    pairs: Counter[tuple[str, str]] = Counter()
    bridges: dict[tuple[str, str], list[str]] = {}
    for d, toks in tokens_per_doc:
        p = d.path or UNSORTED
        for t in toks & rare:
            for other_path in docs_by_path:
                if other_path == p:
                    continue
                if any(t in (x.text or "").lower() for x in docs_by_path[other_path]):
                    key = tuple(sorted((p, other_path)))
                    pairs[key] += 1
                    bridges.setdefault(key, []).append(t)

    suggestions = [
        {"between": list(pair), "shared_terms": sorted(set(bridges[pair]))[:6], "strength": n}
        for pair, n in pairs.most_common(12)
        if n >= 2
    ]
    return {"cross_branch_bridges": suggestions, "counts": {"rare_terms": len(rare)}}


def report_payload(tree: Tree, docs: list[Doc], books: list[Book], stale_days: int = 45) -> dict:
    """Everything the PWA + grove report needs, in one JSON."""
    return {
        "tree": tree.web_json(docs, books),
        "gaps": gaps(tree, docs, stale_days),
        "reading": reading(tree, books),
        "oracle": oracle(tree, docs),
    }
