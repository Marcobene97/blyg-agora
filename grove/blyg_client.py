"""Fetch items from a blyg origin (spec 0.4 surfaces: blyg.json, feed.xml, items/{id}.json).

Local origins (file://...) are supported so the tool can ingest its own blyg-out.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from .model import Doc

UA = {"User-Agent": "blyg-agora/0.1 (+grove)"}


def _read(url: str) -> str:
    if url.startswith("file://"):
        return Path(url[len("file://"):]).read_text(encoding="utf-8")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _local(tag: str) -> str:
    return tag.split("}", -1)[-1]


def parse_feed(xml_text: str) -> list[dict]:
    """Extract (id, version, link, pubdate) tuples from a Blygger RSS 2.0 feed."""
    root = ET.fromstring(xml_text)
    out: list[dict] = []
    for item in root.iter():
        if _local(item.tag) != "item":
            continue
        rec: dict = {}
        for child in item:
            name = _local(child.tag)
            if name == "guid" and child.text:
                m = re.match(r"blyg:([0-9a-z]{26}):v(\d+)", child.text.strip())
                if m:
                    rec["id"], rec["version"] = m.group(1), int(m.group(2))
            elif name == "link" and child.text:
                rec["link"] = child.text.strip()
            elif name == "pubDate" and child.text:
                rec["pubDate"] = child.text.strip()
        if rec.get("id"):
            out.append(rec)
    return out


def fetch_blyg(origin: str) -> tuple[dict, list[Doc]]:
    """Return (manifest, docs). origin is the blyg base URL, e.g. https://x.com/blyg/"""
    base = origin if origin.endswith("/") else origin + "/"
    manifest = json.loads(_read(base + "blyg.json"))
    try:
        feed = parse_feed(_read(base + "feed.xml"))
    except (urllib.error.URLError, FileNotFoundError, ET.ParseError):
        feed = []
    item_tpl = manifest.get("item") or manifest.get("items") or "items/{id}.json"
    docs: list[Doc] = []
    seen: set[str] = set()
    for rec in feed:
        blyg_id = rec["id"]
        if blyg_id in seen:
            continue
        seen.add(blyg_id)
        item_url = base + item_tpl.format(id=blyg_id)
        try:
            item = json.loads(_read(item_url))
        except (urllib.error.URLError, FileNotFoundError, json.JSONDecodeError):
            continue
        if item.get("kind") == "withdrawn":
            continue
        docs.append(
            Doc(
                key=f"blyg:{base}:{blyg_id}",
                source="blyg",
                text=item.get("content_md") or "",
                at=item.get("at") or rec.get("pubDate", ""),
                url=item.get("page") or rec.get("link") or item_url,
                origin=base,
                blyg_id=blyg_id,
                version=item.get("version") or rec.get("version"),
            )
        )
    return manifest, docs
