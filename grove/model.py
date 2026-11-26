"""Shared data models for blyg-agora."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict


@dataclass
class Doc:
    """One ingestible text unit from any soil."""

    key: str            # stable: "{source}:{origin path or file}:{native id}"
    source: str         # "blyg" | "logseq" | "blog"
    title: str = ""     # page title if the soil has one (blygs are titleless)
    text: str = ""
    at: str = ""        # ISO 8601 date, best effort
    url: str = ""
    origin: str = ""    # blyg origin for transclusion refs
    blyg_id: str = ""   # 26-char id when the doc IS a blyg item
    version: int | None = None  # item version when known (feed GUIDs), for §10.2 baking
    path: str = ""      # theme path assigned by the semantic layer, e.g. "practice/tools/cli"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Book:
    """One row of a Goodreads export."""

    title: str
    author: str = ""
    rating: int = 0          # My Rating, 0 = unrated
    shelves: str = ""        # Bookshelves, comma-joined
    date_read: str = ""
    path: str = ""           # tree branch the book is grafted onto ("" = unsorted)

    def to_dict(self) -> dict:
        return asdict(self)


def shelf_list(shelves: str) -> list[str]:
    """Comma-joined shelves string -> clean list (shared by lenses + web payload)."""
    return [s.strip() for s in (shelves or "").split(",") if s.strip()]
