"""Ingest a Goodreads library export (CSV)."""
from __future__ import annotations

import csv
from pathlib import Path

from ..model import Book

_ALIASES = {
    "title": "title",
    "author": "author",
    "author l-f": "author",
    "my rating": "rating",
    "bookshelves": "shelves",
    "date read": "date_read",
}


def ingest_goodreads(csv_path: str | Path) -> list[Book]:
    path = Path(csv_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"goodreads csv not found: {path}")
    books: list[Book] = []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            rec = {}
            for k, v in row.items():
                norm = _ALIASES.get((k or "").strip().lower())
                if norm:
                    rec[norm] = (v or "").strip()
            if not rec.get("title"):
                continue
            try:
                rating = int(float(rec.get("rating") or 0))
            except ValueError:
                rating = 0
            books.append(
                Book(
                    title=rec["title"],
                    author=rec.get("author", ""),
                    rating=rating,
                    shelves=rec.get("shelves", ""),
                    date_read=rec.get("date_read", ""),
                )
            )
    return books
