"""Static Blygger-spec (protocol v0.3, level 2) publisher.

Publishes the *grove report* thread as a conformant static blyg under paths.blyg_out:
blyg.json manifest, feed.xml (full blyg: vocabulary), items/{id}.json item documents,
items/index.json archive, irrevocable pins at items/{id}/v{n}.json, permalink pages.

Spec shapes implemented (github.com/blygger/blygger-spec, docs/protocol-v0.3.md):
§5 item docs (blyg "0.3", created/updated, no titles), §5.7 generated[] disclosure,
§6 manifest + archive index, §7 feed (derived titles, blyg:* elements, dc:creator),
§8 reduced pin documents, §10 transclusion grammar with publish-time resolution.

One documented deviation: the spec says unresolvable ![[id]] directives and [[id]]
links MUST be publish errors; here they render inert (code / plain text) and are
returned as warnings instead, so a first run never hard-fails on a dangling ref.
"""
from __future__ import annotations

import html
import json
import re
import xml.sax.saxutils as sx
from datetime import datetime, timezone
from pathlib import Path

from ..config import Config
from ..ids import content_hash, new_id
from ..llm import LLMClient, LLMError
from ..model import Doc
from ..tree import Tree, UNSORTED

BLYG_KEY = "0.3"                       # protocol version carried by every JSON doc (§3.1)
NS = "https://blygger.org/ns/0.1"      # namespace URI: permanent token, never tracks version (§7)
LEVEL = 2
GENERATOR = "blyg-agora/0.1.0"

ID_RE = re.compile(r"[0-9a-z]{26}")
DIRECTIVE_RE = re.compile(r"!\[\[([0-9a-z]{26})\]\]", re.IGNORECASE)
RESERVED_VERSIONED_RE = re.compile(r"!\[\[[0-9a-z]{26}@v\d+\]\]", re.IGNORECASE)
INLINE_REF_RE = re.compile(r"(?<!\!)\[\[([0-9a-z]{26})(?:\s*\|\s*([^\]]*))?\]\]", re.IGNORECASE)
TK_RE = re.compile(r"\[TK\].*?\[/TK\]", re.DOTALL)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rfc822(dt_iso: str) -> str:
    dt = datetime.fromisoformat(dt_iso.replace("Z", "+00:00")) if dt_iso else datetime.now(timezone.utc)
    return dt.strftime("%a, %d %b %Y %H:%M:%S GMT")


def _page_url(cfg: Config, item_id: str) -> str:
    return cfg.blyg.origin.rstrip("/") + f"/items/{item_id}/"


def _item_url(cfg: Config, item_id: str) -> str:
    return cfg.blyg.origin.rstrip("/") + f"/items/{item_id}.json"


def _excerpt(text: str, limit: int = 80) -> str:
    t = re.sub(r"\s+", " ", re.sub(r"[#>*`_\[\]!]", "", (text or ""))).strip()
    return t[:limit] + ("…" if len(t) > limit else "")


# ---------------------------------------------------------------------------
# ledger: stable ids/versions across runs (state/ledger.json)
# ---------------------------------------------------------------------------

def _load_ledger(cfg: Config) -> dict:
    p = cfg.state_dir() / "ledger.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"version": 1, "items": {}}


def _save_ledger(cfg: Config, ledger: dict) -> None:
    p = cfg.state_dir() / "ledger.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# markdown rendering + transclusion baking (§10)
# ---------------------------------------------------------------------------

def _resolve_target(docs: list[Doc], item_id: str) -> Doc | None:
    """§10.2 resolution: local first, then imported; None = unresolvable."""
    matches = [d for d in docs if (d.blyg_id or "").lower() == item_id]
    return matches[0] if matches else None


def _bake_transclusion(cfg: Config, target: Doc, selection: list[str] | None) -> tuple[str, dict]:
    """Bake one transclusion snapshot; returns (html, provenance entry)."""
    version = target.version or 1
    remote = bool(target.origin) and target.origin.rstrip("/") != cfg.blyg.origin.rstrip("/")
    attrs = [f'class="blyg-transclusion{" blyg-partial" if selection else ""}"',
             f'data-blyg-id="{target.blyg_id}"', f'data-blyg-version="{version}"']
    if remote:
        attrs.append(f'data-blyg-origin="{html.escape(target.origin, quote=True)}"')
    if selection:
        body = "".join(f"<p>{html.escape(line)}</p>" for line in selection)
    else:
        body = md_to_html(target.text or "")
    entry: dict = {"id": target.blyg_id, "version": version}
    if remote:
        entry["origin"] = target.origin
    if selection:
        entry["selector"] = {"exact": "\n".join(selection)}
    return f"<blockquote {' '.join(attrs)}>{body}</blockquote>", entry


def _render_inline(cfg: Config, text: str, docs: list[Doc], warnings: list[str]) -> str:
    """Inline markdown; [[id]] internal links render as silent anchors (§10.1)."""
    t = html.escape(text)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', t)

    def link(m: re.Match) -> str:
        item_id, label = m.group(1).lower(), m.group(2) or ""
        target = _resolve_target(docs, item_id)
        if target is None:
            warnings.append(f"unresolvable inline link [[{item_id}]] — rendered inert (spec: publish error)")
            return f"<code>[[{item_id}]]</code>"
        return f'<a href="{html.escape(_page_url(cfg, target.blyg_id), quote=True)}">{html.escape(label or item_id)}</a>'

    return INLINE_REF_RE.sub(link, t)


def md_to_html(md: str) -> str:
    """Plain markdown subset (no transclusion awareness): headings, emphasis, links,
    paragraphs, plain blockquotes. Used for fragment bodies and baked snapshots."""
    out: list[str] = []
    for block in re.split(r"\n\s*\n", md.strip()):
        lines = block.splitlines()
        if all(l.startswith(">") for l in lines if l.strip()):
            body = "<br/>".join(html.escape(l.lstrip("> ").rstrip()) for l in lines if l.strip())
            out.append(f"<blockquote>{body}</blockquote>")
            continue
        if lines and lines[0].startswith("#"):
            level = min(len(lines[0]) - len(lines[0].lstrip("#")), 4)
            out.append(f"<h{level}>{html.escape(lines[0].lstrip('#').strip())}</h{level}>")
            lines = lines[1:]
        para = [_render_inline_plain(l) for l in lines]
        out.append("<p>" + "<br/>".join(para) + "</p>")
    return "\n".join(out)


def _render_inline_plain(text: str) -> str:
    t = html.escape(text)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', t)
    return t


def render_thread(cfg: Config, md: str, docs: list[Doc]) -> tuple[str, list[dict], list[str]]:
    """Thread rendering with §10 grammar: whole/partial transclusion directives,
    inline [[id]] links, plain markdown. Returns (content_html, transclusions, warnings)."""
    out: list[str] = []
    provenance: list[dict] = []
    warnings: list[str] = []
    if RESERVED_VERSIONED_RE.search(md):
        raise ValueError("reserved directive form ![[id@vN]] — 0.3 publishers must reject it (§10.1)")

    for block in re.split(r"\n\s*\n", md.strip()):
        lines = [l for l in block.splitlines() if l.strip()]
        if not lines:
            continue
        m = re.fullmatch(r"\s*!\[\[([0-9a-z]{26})\]\]\s*", lines[0], re.IGNORECASE)
        if m:
            item_id = m.group(1).lower()
            target = _resolve_target(docs, item_id)
            if target is None:
                warnings.append(f"unresolvable transclusion ![[{item_id}]] — rendered inert (spec: publish error)")
                out.append(f"<p><code>![[{item_id}]]</code></p>")
                continue
            selection: list[str] | None = None
            rest = lines[1:]
            if rest and all(l.startswith(">") for l in rest):
                # partial transclusion: directive + blockquote, no blank line (§10.1)
                selection = [l.lstrip("> ").rstrip() for l in rest]
                needle = " ".join(selection)
                hay = re.sub(r"\s+", " ", target.text or "")
                if needle and needle not in hay and not any(s in hay for s in selection):
                    warnings.append(f"partial selection not found in {item_id} snapshot — baking as plain quote")
                    selection = None
            baked, entry = _bake_transclusion(cfg, target, selection)
            provenance.append(entry)
            out.append(baked)
            continue
        # ordinary markdown block
        if all(l.startswith(">") for l in lines):
            body = "<br/>".join(html.escape(l.lstrip("> ").rstrip()) for l in lines)
            out.append(f"<blockquote>{body}</blockquote>")
            continue
        if lines[0].startswith("#"):
            level = min(len(lines[0]) - len(lines[0].lstrip("#")), 4)
            out.append(f"<h{level}>{html.escape(lines[0].lstrip('#').strip())}</h{level}>")
            lines = lines[1:]
        para = [_render_inline(cfg, l, docs, warnings) for l in lines]
        out.append("<p>" + "<br/>".join(para) + "</p>")
    return "\n".join(out), provenance, warnings


# ---------------------------------------------------------------------------
# [TK] autofill (§5.7 generated[] disclosure)
# ---------------------------------------------------------------------------

def resolve_tk(cfg: Config, md: str, sources: list[dict] | None = None) -> tuple[str, list[dict], list[str]]:
    """[TK]instruction[/TK]: autofill via the configured LLM when enabled, else strip.

    The instruction itself never publishes. Autofilled text is disclosed via a
    generated[] record {sources, model, at}; the fills are also returned so
    wrap_generated() can add blyg-tk-gen spans to content_html (§5.7).
    """
    slots = TK_RE.findall(md)
    generated: list[dict] = []
    fills: list[str] = []
    if not slots:
        return md, generated, fills
    llm = LLMClient(cfg.llm)
    if cfg.publish.autofill_tk and llm.available():
        idx = 0

        def sub_one(_m: re.Match) -> str:
            nonlocal idx
            fill = fills[idx] if idx < len(fills) else ""
            idx += 1
            return fill or "…"

        for instruction in slots:
            try:
                fills.append(
                    llm.chat(
                        "You are the autofill engine of a blyg writing tool. Fulfil the "
                        "instruction in at most 3 sentences, first person, plain text only.",
                        instruction,
                    ).strip()
                )
            except LLMError:
                fills.append("")
        md = TK_RE.sub(sub_one, md)
        generated.append({"sources": list(sources or []), "model": cfg.llm.model, "at": _now()})
    else:
        md = TK_RE.sub("", md)
        md = re.sub(r"[ \t]+\n", "\n", md)
        md = re.sub(r"\n{3,}", "\n\n", md).strip() + "\n"
    return md, generated, [f for f in fills if f and f != "…"]


def wrap_generated(content_html: str, fills: list[str]) -> str:
    """Wrap autofilled text in permanent blyg-tk-gen spans in content_html (§5.7)."""
    for fill in fills:
        if not fill:
            continue
        needle = html.escape(fill)
        if needle in content_html:
            content_html = content_html.replace(
                needle, f'<span class="blyg-tk-gen">{needle}</span>', 1
            )
    return content_html


# ---------------------------------------------------------------------------
# item assembly (§5)
# ---------------------------------------------------------------------------

def build_item(
    cfg: Config,
    md: str,
    docs: list[Doc],
    *,
    kind: str = "thread",
    created: str | None = None,
    version: int = 1,
    changelog: list[dict] | None = None,
    generated: list[dict] | None = None,
    id_: str | None = None,
) -> tuple[dict, list[str]]:
    """Assemble a spec §5 item document. Returns (item, warnings)."""
    item_id = id_ or new_id()
    warnings: list[str] = []
    if kind == "thread":
        content_html, transclusions, warnings = render_thread(cfg, md, docs)
    else:
        content_html, transclusions = md_to_html(md), None
    at = changelog[-1]["at"] if changelog else _now()
    item: dict = {
        "blyg": BLYG_KEY,
        "id": item_id,
        "kind": kind,
        "origin": cfg.blyg.origin,
        "page": f"items/{item_id}/",
        "author": {"name": cfg.blyg.author_name, "url": cfg.blyg.author_url},
        "created": created or at,
        "updated": at,
        "version": version,
        "content_md": md,
        "content_html": content_html,
        "content_hash": content_hash(md),
        "media": [],
        "changelog": changelog or [{"version": version, "at": at, "note": "initial publication"}],
    }
    if kind == "thread":  # threads ALWAYS carry transclusions (§10.3); fragments omit
        item["transclusions"] = transclusions
    if generated:
        item["generated"] = generated
    return item, warnings


# ---------------------------------------------------------------------------
# surfaces: item doc, pin, manifest, index, feed, page
# ---------------------------------------------------------------------------

def write_item(cfg: Config, out_dir: Path, item: dict, pin: bool = False) -> Path:
    d = out_dir / "items" / item["id"]
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{item['id']}.json"
    if pin:  # §5.2: the changelog entry records that this version is pinned
        for entry in item.get("changelog", []):
            if entry.get("version") == item["version"]:
                entry["pinned"] = True
    p.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    if pin:
        pin_doc = {
            "blyg": BLYG_KEY,
            "id": item["id"],
            "kind": item["kind"],
            "version": item["version"],
            "at": item["updated"],
            "note": (item.get("changelog") or [{}])[-1].get("note", ""),
            "pinned": True,
            "origin": item["origin"],
            "author": item["author"],
            "content_md": item["content_md"],
            "content_html": item["content_html"],
            "content_hash": item["content_hash"],
        }
        if item["kind"] == "thread":  # §8: pins carry provenance + generation for threads
            pin_doc["transclusions"] = item.get("transclusions", [])
            if item.get("generated"):
                pin_doc["generated"] = item["generated"]
        pin_dir = d / f"v{item['version']}"
        pin_dir.mkdir(parents=True, exist_ok=True)
        (pin_dir / f"v{item['version']}.json").write_text(
            json.dumps(pin_doc, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return p


def write_manifest(cfg: Config, out_dir: Path, updated: str) -> None:
    b = cfg.blyg
    manifest = {
        "blyg": BLYG_KEY,
        "level": LEVEL,
        "generator": GENERATOR,
        "generator_url": b.generator_url or "https://github.com/Marcobene97/blyg-agora",
        "site": b.origin,
        "title": b.title,
        "author": {"name": b.author_name, "url": b.author_url},
        "feed": "feed.xml",
        "items": "items/index.json",
        "updated": updated,
    }
    (out_dir / "blyg.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def write_index(cfg: Config, out_dir: Path, items: list[dict]) -> None:
    """Archive index §6.2: every item ever, objects not ids, updated DESC."""
    rows = [
        {"id": i["id"], "kind": i["kind"], "created": i["created"], "updated": i["updated"], "version": i["version"]}
        for i in items
    ]
    rows.sort(key=lambda r: r["updated"], reverse=True)
    (out_dir / "items" / "index.json").write_text(
        json.dumps({"updated": _now(), "items": rows}, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def write_feed(cfg: Config, out_dir: Path, items: list[dict], updated: str) -> None:
    """Feed §7: derived titles, full blyg:* vocabulary, dc:creator, latest HTML."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:blyg="%s" xmlns:atom="http://www.w3.org/2005/Atom" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">' % NS,
        "<channel>",
        f"<title>{sx.escape(cfg.blyg.title)}</title>",
        f"<link>{sx.escape(cfg.blyg.origin)}</link>",
        "<description>grove report — blyg-agora</description>",
        f"<lastBuildDate>{_rfc822(updated)}</lastBuildDate>",
        f"<blyg:level>{LEVEL}</blyg:level>",
        f'<blyg:manifest>{sx.escape(cfg.blyg.origin.rstrip("/"))}/blyg.json</blyg:manifest>',
        f'<atom:link href="{sx.escape(cfg.blyg.origin.rstrip("/"))}/feed.xml" rel="self" type="application/rss+xml"/>',
    ]
    for it in items:
        note = (it.get("changelog") or [{}])[-1].get("note", "")
        title = f"{note} — {_excerpt(it['content_md'])}" if note else _excerpt(it["content_md"])
        lines += [
            "<item>",
            f"<guid isPermaLink=\"false\">blyg:{it['id']}:v{it['version']}</guid>",
            f"<link>{sx.escape(_page_url(cfg, it['id']))}</link>",
            f"<title>{sx.escape(title)}</title>",
            f"<description><![CDATA[{it.get('content_html', '')}]]></description>",
            f"<pubDate>{_rfc822(it['updated'])}</pubDate>",
            f"<blyg:id>{sx.escape(it['id'])}</blyg:id>",
            f"<blyg:kind>{sx.escape(it['kind'])}</blyg:kind>",
            f"<blyg:version>{it['version']}</blyg:version>",
            f"<blyg:created>{sx.escape(it['created'])}</blyg:created>",
            f"<blyg:item>{sx.escape(_item_url(cfg, it['id']))}</blyg:item>",
        ]
        if cfg.blyg.author_name:
            lines.append(f"<dc:creator>{sx.escape(cfg.blyg.author_name)}</dc:creator>")
        lines.append("</item>")
    lines += ["</channel>", "</rss>"]
    (out_dir / "feed.xml").write_text("\n".join(lines), encoding="utf-8")


def write_page(cfg: Config, out_dir: Path, item: dict) -> None:
    d = out_dir / "items" / item["id"]
    d.mkdir(parents=True, exist_ok=True)
    origin = cfg.blyg.origin.rstrip("/")
    page = (
        "<!doctype html><html><head><meta charset='utf-8'/>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'/>"
        f"<title>{html.escape(cfg.blyg.title)}</title>"
        f"<link rel='blyg' href='{html.escape(origin)}/blyg.json'/>"
        f"<link rel='alternate' type='application/json' href='{html.escape(_item_url(cfg, item['id']))}'/>"
        "</head><body><article>"
        + item.get("content_html", "")
        + f"<footer><a href='{html.escape(origin)}/blyg.json'>blyg.json</a></footer>"
        "</article></body></html>"
    )
    (d / "index.html").write_text(page, encoding="utf-8")


# ---------------------------------------------------------------------------
# grove report content
# ---------------------------------------------------------------------------

def render_grove_report(
    cfg: Config,
    tree: Tree,
    docs: list[Doc],
    payload: dict,
) -> str:
    """The daily demo thread: what moved in the grove, gaps found, books grafted.

    Contains no timestamps: content_hash covers content_md, so unchanged content
    must render byte-identical to republish without a version bump.
    """
    stats = payload["tree"]["stats"]
    gaps = payload["gaps"]
    reading = payload["reading"]
    oracle = payload["oracle"]

    lines: list[str] = ["# grove report", ""]
    lines.append(
        f"{stats['docs_total']} documents across {len(tree.all_paths())} branches, "
        f"{stats['books_total']} books grafted."
    )
    lines.append("")

    top: list[dict] = []

    def walk(node: dict):
        if node["stats"]["docs_own"] > 0:
            top.append(node)
        for c in node["children"]:
            walk(c)

    walk(payload["tree"])
    top.sort(key=lambda n: -n["stats"]["docs_total"])
    if top:
        lines.append("## densest branches")
        for n in top[:5]:
            lines.append(f"- **{n['path']}** — {n['stats']['docs_total']} docs, {n['stats']['books_total']} books")
        lines.append("")

    if gaps["quoted_not_written"]:
        lines.append("## quoted, never written")
        for g in gaps["quoted_not_written"][:8]:
            lines.append(f"- `{g['id']}` quoted {g['times']}x — stub requested [TK]draft stub for quoted item {g['id']}[/TK]")
        lines.append("")

    if gaps["thin_branches"]:
        lines.append("## thin branches")
        for t in gaps["thin_branches"][:6]:
            lines.append(f"- {t['path']} ({t['docs']} docs)")
        lines.append("")

    if oracle["cross_branch_bridges"]:
        lines.append("## bridges between branches")
        for b in oracle["cross_branch_bridges"][:6]:
            lines.append(f"- {b['between'][0]} <-> {b['between'][1]}: {', '.join(b['shared_terms'])}")
        lines.append("")

    if reading["unassigned"]:
        lines.append("## books not yet grafted")
        for b in reading["unassigned"][:8]:
            lines.append(f"- {b['title']} — {b['author']}")
        lines.append("")

    lines.append(
        "Built from my own corpus with [blyg-agora](https://github.com/Marcobene97/blyg-agora). "
        "Lenses: map, gaps, reading, layer."
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# the publish round
# ---------------------------------------------------------------------------

def publish(cfg: Config, tree: Tree, docs: list[Doc], payload: dict, *, pin: bool = True) -> dict:
    """One publishing round: new grove-report thread, or a version bump on change."""
    out_dir = cfg.blyg_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = _load_ledger(cfg)

    # §5.7 sources: own-origin item ids whose content fed this generation
    sources = [
        {"id": d.blyg_id, "version": d.version or 1}
        for d in docs
        if d.blyg_id and (d.origin or "").rstrip("/") == cfg.blyg.origin.rstrip("/")
    ]
    md, generated, fills = resolve_tk(cfg, render_grove_report(cfg, tree, docs, payload), sources=sources)

    entry = ledger["items"].get("grove-report")
    warnings: list[str] = []
    item: dict
    changed = True
    if entry:
        old_path = out_dir / "items" / entry["id"] / f"{entry['id']}.json"
        if old_path.exists():
            old = json.loads(old_path.read_text(encoding="utf-8"))
            if old.get("content_hash") == content_hash(md):
                item = old  # nothing changed; republish surfaces only
                changed = False
            else:
                now = _now()
                item = dict(old)
                item["version"] = old["version"] + 1
                item["updated"] = now
                item["content_md"] = md
                item["content_hash"] = content_hash(md)
                item["generated"] = generated
                item["changelog"] = old.get("changelog", []) + [
                    {"version": item["version"], "at": now, "note": "grove refresh"}
                ]
                html_r, _prov, warn = render_thread(cfg, md, docs)
                item["content_html"] = wrap_generated(html_r, fills)
                warnings.extend(warn)
                entry["version"] = item["version"]
                entry["last_hash"] = item["content_hash"]
        else:
            item, warnings = build_item(
                cfg, md, docs, id_=entry["id"], version=entry["version"], created=entry["created"], generated=generated
            )
            if generated:
                item["content_html"] = wrap_generated(item["content_html"], fills)
    else:
        item, warnings = build_item(cfg, md, docs, kind="thread", generated=generated)
        if generated:
            item["content_html"] = wrap_generated(item["content_html"], fills)
        ledger["items"]["grove-report"] = {
            "id": item["id"],
            "created": item["created"],
            "version": item["version"],
            "last_hash": item["content_hash"],
        }

    write_item(cfg, out_dir, item, pin=pin)
    write_page(cfg, out_dir, item)
    write_index(cfg, out_dir, [item])
    write_manifest(cfg, out_dir, item["updated"])
    write_feed(cfg, out_dir, [item], item["updated"])
    _save_ledger(cfg, ledger)

    return {
        "item_id": item["id"],
        "version": item["version"],
        "out": str(out_dir),
        "changed": changed,
        "warnings": warnings,
    }
