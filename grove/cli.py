"""blyg-agora CLI: gather -> classify -> lenses -> build-web -> publish."""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
from pathlib import Path

from . import webbuild
from .publish import publisher
from .classify import classify_docs, save_state
from .config import Config
from .ingest import gather_docs
from .ingest.goodreads import ingest_goodreads
from .lenses import report_payload
from .model import Book, Doc
from .tree import Tree, UNSORTED

DOC_FIELDS = ("key", "source", "title", "text", "at", "url", "origin", "blyg_id", "version", "path")
BOOK_FIELDS = ("title", "author", "rating", "shelves", "date_read", "path")


def _cfg(args) -> Config:
    path = getattr(args, "config", None) or os.environ.get("AGORA_CONFIG") or "config.json"
    return Config.load(path)


def _docs_from_state(state: dict) -> list[Doc]:
    return [Doc(**{k: d[k] for k in DOC_FIELDS if k in d and d[k] is not None}) for d in state.get("docs", [])]


def _books_from_state(state: dict) -> list[Book]:
    return [Book(**{k: b[k] for k in BOOK_FIELDS if k in b and b[k] is not None}) for b in state.get("books", [])]


def _tree_from_state(state: dict) -> Tree:
    if not state.get("tree"):
        raise SystemExit("no tree in state — run `classify` (or `tree-import`) first")
    return Tree.from_dict(state["tree"])


def _read_state(cfg: Config) -> dict:
    p = cfg.state_dir() / "state.json"
    if not p.exists():
        raise SystemExit(f"no state yet ({p}) — run `python3 grove.py gather` first")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise SystemExit(f"corrupt state ({p}): {err}") from err


def _merge_docs_into_state(cfg: Config, docs: list[Doc], warnings: list[str]) -> dict:
    """Persist gathered docs, keeping previously assigned paths."""
    cfg.state_dir().mkdir(parents=True, exist_ok=True)
    p = cfg.state_dir() / "state.json"
    state: dict = {}
    if p.exists():
        try:
            state = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            state = {}
    old_paths = {d.get("key"): d.get("path", UNSORTED) for d in state.get("docs", [])}
    for d in docs:
        d.path = old_paths.get(d.key, UNSORTED)
    state["docs"] = [d.to_dict() for d in sorted(docs, key=lambda x: x.key)]
    state["warnings"] = warnings
    p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state


# ---------------- commands ----------------

def cmd_init(args) -> None:
    root = Path(__file__).resolve().parent.parent
    example = root / "config.example.json"
    target = Path(getattr(args, "config", None) or os.environ.get("AGORA_CONFIG") or "config.json")
    if target.exists():
        print(f"{target} already exists — nothing to do")
        return
    if not example.exists():
        raise SystemExit(f"missing template {example}")
    shutil.copyfile(example, target)
    print(f"wrote {target}")
    print("next: edit sources/llm in it, then:  python3 grove.py gather")


def cmd_gather(args) -> None:
    cfg = _cfg(args)
    docs, warnings = gather_docs(cfg)
    _merge_docs_into_state(cfg, docs, warnings)
    by_source: dict[str, int] = {}
    for d in docs:
        by_source[d.source] = by_source.get(d.source, 0) + 1
    print(f"gathered {len(docs)} docs: " + ", ".join(f"{k}={v}" for k, v in sorted(by_source.items())))
    for w in warnings:
        print(f"warning: {w}")


def cmd_classify(args) -> None:
    cfg = _cfg(args)
    docs, warnings = gather_docs(cfg)
    books = ingest_goodreads(cfg.sources.goodreads_csv) if cfg.sources.goodreads_csv else []
    state = classify_docs(cfg, docs, books, refresh=args.refresh, tree_file=args.tree_file)
    tree = Tree.from_dict(state["tree"])
    counts: dict[str, int] = {}
    for d in state["docs"]:
        counts[d.get("path", UNSORTED)] = counts.get(d.get("path", UNSORTED), 0) + 1
    print(f"tree: {len(tree.all_paths())} branches, {len(state['docs'])} docs, {len(state['books'])} books")
    for path in sorted(counts):
        print(f"  {path}: {counts[path]}")
    for w in state.get("warnings", []):
        print(f"warning: {w}")


def _print_gaps(g: dict) -> None:
    c = g["counts"]
    print(f"docs={c['docs']}  dangling_refs={c['dangling_refs']}  thin_branches={c['thin_branches']}  stale={c['stale']}")
    if g["quoted_not_written"]:
        print("\nquoted, never written (stub candidates):")
        for x in g["quoted_not_written"]:
            print(f"  {x['id']}  x{x['times']}")
    if g["thin_branches"]:
        print("\nthin branches:")
        for x in g["thin_branches"]:
            print(f"  {x['path']} ({x['docs']} docs)")


def cmd_gaps(args) -> None:
    from .lenses import gaps as gaps_lens

    cfg = _cfg(args)
    state = _read_state(cfg)
    _print_gaps(gaps_lens(_tree_from_state(state), _docs_from_state(state), cfg.publish.stale_days))


def cmd_oracle(args) -> None:
    from .lenses import oracle as oracle_lens

    cfg = _cfg(args)
    state = _read_state(cfg)
    out = oracle_lens(_tree_from_state(state), _docs_from_state(state))
    if not out["cross_branch_bridges"]:
        print("no cross-branch bridges found")
        return
    print("bridges between branches:")
    for b in out["cross_branch_bridges"]:
        print(f"  {b['between'][0]} <-> {b['between'][1]}  ({b['strength']} shared rare terms: {', '.join(b['shared_terms'])})")


def cmd_read(args) -> None:
    from .lenses import reading as reading_lens

    cfg = _cfg(args)
    state = _read_state(cfg)
    out = reading_lens(_tree_from_state(state), _books_from_state(state))
    print(f"books={out['counts']['books']}  assigned={out['counts']['assigned']}")
    for br in out["branches"]:
        print(f"  {br['path']}: {len(br['books'])} books")
    if out["unassigned"]:
        print(f"  unassigned: {len(out['unassigned'])}")


def cmd_tree_export(args) -> None:
    cfg = _cfg(args)
    state = _read_state(cfg)
    out_dir = cfg.state_dir() / "derived"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "tree.json"
    payload = state.get("tree") or {"children": []}
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"exported {out} — edit names/branches, then: python3 grove.py tree-import {out}")


def cmd_tree_import(args) -> None:
    cfg = _cfg(args)
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    tree = Tree.from_children_payload(data) if isinstance(data, dict) and "children" in data else Tree.from_dict(data)
    p = cfg.state_dir() / "state.json"
    state: dict = {}
    if p.exists():
        state = json.loads(p.read_text(encoding="utf-8"))
    state["tree"] = tree.to_dict()
    save_state(cfg, state)
    print(f"imported tree with {len(tree.all_paths())} branches — rerun `classify` to reassign docs")


def cmd_build_web(args) -> None:
    cfg = _cfg(args)
    state = _read_state(cfg)
    tree = _tree_from_state(state)
    docs, books = _docs_from_state(state), _books_from_state(state)
    payload = report_payload(tree, docs, books, cfg.publish.stale_days)
    out = webbuild.build_site(cfg, payload)
    print(f"site ready: {out['index']}  (open index.html — works from file:// on iPhone)")


def cmd_publish(args) -> None:
    cfg = _cfg(args)
    state = _read_state(cfg)
    tree = _tree_from_state(state)
    docs, books = _docs_from_state(state), _books_from_state(state)
    payload = report_payload(tree, docs, books, cfg.publish.stale_days)
    res = publisher.publish(cfg, tree, docs, payload, pin=not args.no_pin)
    print(f"published grove report: {res['item_id']} v{res['version']} ({'changed' if res['changed'] else 'unchanged'})")
    print(f"blyg out: {res['out']}  — serve with: python3 -m http.server -d {res['out']} 8000")
    for w in res.get("warnings", []):
        print(f"warning: {w}")


def cmd_all(args) -> None:
    cmd_gather(args)
    try:
        cmd_classify(args)
    except SystemExit:
        raise
    except Exception as err:  # LLM down / no key: keep going with existing state
        print(f"classify skipped: {err}")
    cmd_build_web(args)
    cmd_publish(args)


# ---------------- demo ----------------

DEMO_TREE = {
    "children": [
        {"name": "systems", "desc": "how things work", "children": [
            {"name": "protocols", "desc": "blyg, networks, standards"},
            {"name": "tools", "desc": "software I actually use"},
        ]},
        {"name": "reading", "desc": "notes on books", "children": [
            {"name": "design"},
            {"name": "systems thinking"},
        ]},
        {"name": "fieldnotes", "desc": "daily journal"},
        {"name": "fiction", "desc": "stories and fragments"},
    ]
}

DEMO_DOCS = {
    "protocols.md": (
        "# protocols\n"
        "A blyg is just a directory of JSON files at your own domain.\n"
        "That constraint is the whole social contract: no server, no lock-in.\n"
        "Compare usenet, gopher, indieweb — all directory-shaped at heart.\n"
        "Quoted an item I never wrote: ![[abcdefghijklmnopqrstuvwxyz]]\n"
    ),
    "tools.md": (
        "# tools\n"
        "Logseq for thinking, Obsidian for reading other people's gardens.\n"
        "The PWA needs to work offline on the iPhone; file:// + data.js wins.\n"
    ),
    "blyg-idea.md": (
        "# the grove idea\n"
        "A tree over the corpus answers: what is the grand scheme of things?\n"
        "The gaps lens answers: what is my mind not writing down?\n"
        "Referenced but never wrote: [[zyxwvutsrqponmlkjihgfedcba]]\n"
    ),
    "reading-design.md": (
        "# notes: the timeless way of building\n"
        "Alexander: patterns are alive when they resolve forces.\n"
        "A theme tree for notes is a pattern language for a mind.\n"
    ),
    "reading-systems.md": (
        "# notes: thinking in systems\n"
        "Meadows: leverage points are usually where the feedback loops are invisible.\n"
        "Thin branches in a knowledge tree are exactly that.\n"
    ),
    "fieldnotes-2026-11-25.md": (
        "# 2026-11-25\n"
        "Walked along the canal; the heron was back.\n"
        "Idea: the oracle lens should quote bridges between branches.\n"
    ),
    "fieldnotes-2026-11-26.md": (
        "# 2026-11-26\n"
        "Hackathon day. Ship the grove: map, gaps, reading, layer.\n"
    ),
    "story-fragment.md": (
        "# fragment\n"
        "The archivist kept a garden of quotations, each one a door\n"
        "to a room she had never entered.\n"
    ),
}

DEMO_BOOKS = [
    ["Title", "Author", "My Rating", "Bookshelves", "Date Read"],
    ["The Timeless Way of Building", "Christopher Alexander", "5", "design", "2025/03/12"],
    ["Thinking in Systems", "Donella Meadows", "5", "systems", "2025/06/01"],
    ["Piranesi", "Susanna Clarke", "4", "fiction", "2025/09/22"],
    ["The Design of Everyday Things", "Don Norman", "4", "design", "2024/11/30"],
]


def cmd_demo(args) -> None:
    """End-to-end LLM-less run on a generated sample corpus under demo/."""
    base = Path("demo")
    notes = base / "notes"
    notes.mkdir(parents=True, exist_ok=True)
    for name, md in DEMO_DOCS.items():
        (notes / name).write_text(md, encoding="utf-8")
    with open(base / "goodreads.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(DEMO_BOOKS)
    (base / "tree.json").write_text(json.dumps(DEMO_TREE, indent=2), encoding="utf-8")
    cfg_dict = {
        "llm": {"base_url": "", "model": "llama3.2", "api_key_env": "", "temperature": 0.2},
        "blyg": {
            "origin": "http://localhost:8000",
            "title": "Demo Grove",
            "author_name": "Demo Author",
            "author_url": "http://localhost:8000",
            "generator_url": "https://github.com/Marcobene97/blyg-agora",
        },
        "sources": {"blyg_origins": [], "blog_dirs": ["demo/notes"], "logseq_dir": "", "goodreads_csv": "demo/goodreads.csv"},
        "paths": {"state": "state", "site": "site", "blyg_out": "blyg-out", "web": "web"},
        "publish": {"autofill_tk": False, "stale_days": 45},
    }
    (base / "config.json").write_text(json.dumps(cfg_dict, indent=2), encoding="utf-8")

    cfg = Config.load(str(base / "config.json"))
    docs, warnings = gather_docs(cfg)
    _merge_docs_into_state(cfg, docs, warnings)
    books = ingest_goodreads(cfg.sources.goodreads_csv)
    state = classify_docs(cfg, docs, books, tree_file=str(base / "tree.json"))
    tree = Tree.from_dict(state["tree"])
    state_docs, state_books = _docs_from_state(state), _books_from_state(state)
    payload = report_payload(tree, state_docs, state_books, cfg.publish.stale_days)
    site = webbuild.build_site(cfg, payload)
    res = publisher.publish(cfg, tree, state_docs, payload)

    print("\ndemo complete (no LLM needed):")
    print(f"  corpus       : {len(docs)} docs, {len(books)} books -> {len(tree.all_paths())} branches")
    print(f"  PWA          : {site['index']}   (open directly, or AirDrop the demo/site folder)")
    print(f"  published blyg: {res['out']}  item {res['item_id']} v{res['version']}")
    print("  serve it     : python3 -m http.server -d demo/blyg-out 8000")
    if warnings:
        print("  warnings: " + "; ".join(warnings))
    for w in res.get("warnings", []):
        print(f"  warning: {w}")


# ---------------- entry ----------------

def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="grove", description="blyg-agora — the Grove: a semantic layer for your blyg corpus")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, **kw):
        s = sub.add_parser(name, **kw)
        s.add_argument("--config", default=None, help="path to config.json")
        s.set_defaults(fn=fn)
        return s

    add("init", cmd_init, help="create config.json from config.example.json")
    add("gather", cmd_gather, help="ingest configured soils (blyg origins, logseq, blogs)")
    c = add("classify", cmd_classify, help="build/adopt tree + assign docs (needs a model unless --tree-file or existing tree)")
    c.add_argument("--refresh", action="store_true", help="regenerate the taxonomy even if one exists")
    c.add_argument("--tree-file", default=None, help="adopt a hand-edited tree JSON instead of generating one")
    add("gaps", cmd_gaps, help="quoted-not-written, dangling refs, thin branches, stale docs")
    add("oracle", cmd_oracle, help="cross-branch bridge heuristics")
    add("read", cmd_read, help="books grafted onto branches")
    add("tree-export", cmd_tree_export, help="write state/derived/tree.json for hand editing")
    ti = add("tree-import", cmd_tree_import, help="validate + adopt an edited tree JSON")
    ti.add_argument("file")
    add("build-web", cmd_build_web, help="build site/index.html + data.js PWA")
    pb = add("publish", cmd_publish, help="publish static spec-compliant blyg to blyg-out/")
    pb.add_argument("--no-pin", action="store_true", help="skip writing pin files")
    add("all", cmd_all, help="gather -> classify -> build-web -> publish")
    add("demo", cmd_demo, help="LLM-less end-to-end run on a generated sample corpus")

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
