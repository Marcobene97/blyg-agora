"""LLM semantic layer: bootstrap a theme tree, classify docs, graft books.

All LLM output is validated: unknown paths fall back to "unsorted" and are logged,
so a misbehaving model can never corrupt the tree.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .config import Config
from .llm import LLMClient, LLMError, parse_json_loose
from .model import Book, Doc
from .tree import Tree

UNSORTED = "unsorted"
MAX_DEPTH = 3

TAXONOMY_SYSTEM = """You design small classification trees for a personal knowledge corpus.
Return STRICT JSON: {"children":[{"name":"...","desc":"one line","children":[...]}]}.
Rules: 4-8 top branches; at most 3 levels deep; names are 1-3 lowercase words, no punctuation;
every leaf is reachable; cover the corpus, do not invent branches for content that is absent."""

CLASSIFY_SYSTEM = """You classify documents into a fixed theme tree.
Return STRICT JSON: {"assignments":[{"key":"...","path":"a/b/c"}]}.
Rules: use ONLY paths that exist in the given tree (join with '/'); exactly one assignment per
input document; choose the most specific fitting branch; if nothing fits use "unsorted"."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _snippet(doc: Doc, limit: int = 140) -> str:
    head = re.sub(r"\s+", " ", (doc.text or doc.title or ""))[:limit]
    title = f"{doc.title} — " if doc.title else ""
    return f"{title}{head}"


def _load_state(cfg: Config) -> dict:
    p = cfg.state_dir() / "state.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"version": 1, "tree": None, "docs": [], "books": [], "updated": None}


def save_state(cfg: Config, state: dict) -> Path:
    state["updated"] = _now()
    p = cfg.state_dir() / "state.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def classify_docs(
    cfg: Config,
    docs: list[Doc],
    books: list[Book],
    refresh: bool = False,
    tree_file: str | None = None,
) -> dict:
    """Full pipeline: taxonomy bootstrap -> doc assignment -> book grafting -> state.json.

    tree_file: optional JSON ({"children":[...]} payload or a saved tree dict) adopted
    as the taxonomy instead of generating one — the manual "Layer" workflow.
    """
    llm = LLMClient(cfg.llm)
    state = _load_state(cfg)
    old_paths = {d["key"]: d.get("path", "") for d in state.get("docs", [])}

    if not docs:
        raise LLMError("no documents gathered — configure sources first")

    if tree_file:
        data = json.loads(Path(tree_file).read_text(encoding="utf-8"))
        tree = Tree.from_children_payload(data) if "children" in data else Tree.from_dict(data)
        state["tree"] = tree.to_dict()
    elif state.get("tree") and not refresh:
        tree = Tree.from_dict(state["tree"])
    else:
        if not llm.available():
            raise LLMError("no llm configured and no saved tree — connect a model first (see README: LLM examples)")
        sample = "\n".join(f"- [{d.source}] {_snippet(d)}" for d in docs[:60])
        raw = llm.chat_json(
            TAXONOMY_SYSTEM,
            f"Corpus sample ({len(docs)} docs total, sample below):\n{sample}",
        )
        tree = Tree.from_children_payload(raw)
        state["tree"] = tree.to_dict()

    valid = set(tree.all_paths()) | {UNSORTED}
    assignments: dict[str, str] = {}
    warnings: list[str] = []

    if llm.available():
        batch: list[Doc] = []
        batches: list[list[Doc]] = []
        for d in docs:
            batch.append(d)
            if len(batch) >= 12:
                batches.append(batch)
                batch = []
        if batch:
            batches.append(batch)
        tree_lines = "\n".join("- " + p for p in sorted(tree.all_paths()))
        for b in batches:
            listing = "\n".join(f'{d.key}\t{_snippet(d)}' for d in b)
            try:
                out = llm.chat_json(
                    CLASSIFY_SYSTEM,
                    f"TREE PATHS:\n{tree_lines}\n\nDOCUMENTS:\n{listing}",
                )
                items = out.get("assignments", [])
            except LLMError as err:
                warnings.append(f"batch classify failed: {err}")
                items = []
            got = {a.get("key"): a.get("path", "") for a in items if isinstance(a, dict)}
            for d in b:
                path = got.get(d.key, "")
                if path not in valid:
                    if path:
                        warnings.append(f"unknown path {path!r} for {d.key}")
                    path = UNSORTED
                assignments[d.key] = path

    for d in docs:
        if d.key not in assignments:
            # reuse previous assignment when the LLM was unavailable
            assignments[d.key] = old_paths.get(d.key) if old_paths.get(d.key) in valid else UNSORTED
        d.path = assignments[d.key]

    # graft books onto branches (optional soil; skip silently when no LLM and no old data)
    book_paths: dict[str, str] = {}
    if books:
        old_books = {b["title"]: b.get("path", "") for b in state.get("books", [])}
        if llm.available() and books:
            tree_lines = "\n".join("- " + p for p in tree.all_paths())
            for i in range(0, len(books), 15):
                chunk = books[i : i + 15]
                listing = "\n".join(f"{b.title} — {b.author} [{b.shelves}]" for b in chunk)
                try:
                    out = llm.chat_json(
                        CLASSIFY_SYSTEM,
                        f"Assign each BOOK to a tree path.\nTREE PATHS:\n{tree_lines}\n\nBOOKS:\n{listing}",
                    )
                    got = {a.get("key", ""): a.get("path", "") for a in out.get("assignments", [])}
                except LLMError as err:
                    warnings.append(f"book graft failed: {err}")
                    got = {}
                for b in chunk:
                    path = got.get(b.title, "")
                    if path not in valid:
                        path = old_books.get(b.title, "")
                    book_paths[b.title] = path if path in valid else UNSORTED
        else:
            for b in books:
                book_paths[b.title] = old_books.get(b.title, UNSORTED) if old_books.get(b.title) in valid else UNSORTED

    state["docs"] = [
        {**d.to_dict(), "path": assignments[d.key]}
        for d in sorted(docs, key=lambda x: x.key)
    ]
    state["books"] = [
        {**b.to_dict(), "path": book_paths.get(b.title, UNSORTED)} for b in books
    ]
    state["warnings"] = warnings
    save_state(cfg, state)
    return state
