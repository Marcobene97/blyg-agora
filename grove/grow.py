"""Growing the grove: a tree of themes over the library, a place for every item,
and the few signals worth a look. Every signal is a count you can check; nothing
here is generated prose."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date as Date

from .brain import Model, ModelError

ACTIVE_DAYS = 45
COOLING_DAYS = 180
MOMENTUM_WEIGHT = {"active": 1.0, "cooling": 0.6, "undated": 0.5, "dormant": 0.25}
BATCH = 25
PALETTE = ["#4fd1ff", "#a78bfa", "#3dffb5", "#ffb547", "#ff6b9a", "#c6ff4f", "#7aa2ff", "#ff8f5a"]

_STOP = set("""a about above after again against all also am an and any are as at be because been before
being below between both but by can could did do does doing down during each few for from further had has
have having he her here hers herself him himself his how i if in into is it its itself just like me more
most my myself no nor not now of off on once only or other our ours ourselves out over own same she should
so some such than that the their theirs them themselves then there these they this those through to too
under until up very was we were what when where which while who whom why will with would you your yours
yourself yourselves one two get got make made thing things really much many way ways still even every
use used using new note notes today week day book books read reading might take great good need want think know
time said well first last going actually maybe probably perhaps quite rather something anything everything nothing
people point part kind sort lot lots bit look looks looking seems seem seemed back across around another without
within always never often sometimes yet already untitled fragment post posts write wrote written thing's that's
it's don't i'm isn't doesn't can't won't""".split())

TAXONOMY_SYSTEM = """You organise one person's private notes and reading into a small tree of themes.
Return JSON: {"themes":[{"name":"...","about":"one short sentence","threads":[{"name":"...","about":"one short sentence"}]}]}
Rules: 4 to 7 themes, 2 to 5 threads per theme. Names are 1 to 3 words in Title Case and concrete.
Themes must not overlap. Reflect what the material is actually about; never use catch-alls such as
"Miscellaneous", "General", "Life" or "Other"."""

PLACE_SYSTEM = """You place items into a fixed tree of themes and threads.
Return JSON: {"place":[{"id":"...","theme":"...","thread":"...","also":null}]}
Rules: one entry per item id. Use only theme and thread names from the tree, spelled exactly.
"also" names a second theme only when the item genuinely spans two themes; otherwise null.
If nothing fits, set "theme" to null."""


# ---------------------------------------------------------------- helpers

def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z'-]{2,}", (text or "").lower()) if w not in _STOP}


def _title(word: str) -> str:
    return " ".join(p.capitalize() for p in re.split(r"[-_/\s]+", word) if p)[:40]


def _snippet(text: str, n: int) -> str:
    text = re.sub(r"[#>*_`]|\[\[|\]\]|\(\(|\)\)", "", text or "")
    return re.sub(r"\s+", " ", text).strip()[:n]


def _digest(*parts: str) -> str:
    return hashlib.sha1("\x00".join(parts).encode("utf-8")).hexdigest()[:16]


def _days(day: str, today: str) -> int | None:
    try:
        return (Date.fromisoformat(today) - Date.fromisoformat(day)).days
    except ValueError:
        return None


def momentum(dates: list[str], today: str) -> str:
    ages = [d for d in (_days(x, today) for x in dates if x) if d is not None]
    if not ages:
        return "undated"
    youngest = min(ages)
    if youngest <= ACTIVE_DAYS:
        return "active"
    return "cooling" if youngest <= COOLING_DAYS else "dormant"


# ---------------------------------------------------------------- the tree

def clean_taxonomy(raw: dict) -> list[dict]:
    """Keep only well-formed themes and threads; a bad model reply can't break the tree."""
    themes, seen = [], set()
    for t in (raw or {}).get("themes", [])[:8]:
        name = str((t or {}).get("name", "")).strip()[:40]
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        threads, tseen = [], set()
        for th in t.get("threads", [])[:6]:
            tname = str((th or {}).get("name", "")).strip()[:40]
            if tname and tname.lower() not in tseen:
                tseen.add(tname.lower())
                threads.append({"name": tname, "about": str(th.get("about", ""))[:160], "key": th.get("key", "")})
        if threads:
            themes.append({"name": name, "about": str(t.get("about", ""))[:160], "key": t.get("key", ""), "threads": threads})
    return themes


def taxonomy_from_model(model: Model, notes: list[dict], books: list[dict]) -> list[dict]:
    step = max(1, len(notes) // 150)
    lines = [f"- note: {n['title']}: {_snippet(n['text'], 100)}" for n in notes[::step][:150]]
    read_first = sorted(books, key=lambda b: b["shelf"] != "read")
    lines += [f"- book: {b['title']} by {b['author']}" for b in read_first[:60]]
    themes = clean_taxonomy(model.chat_json(TAXONOMY_SYSTEM, "Material:\n" + "\n".join(lines)))
    if len(themes) < 2:
        raise ModelError("the model did not return a usable set of themes")
    return themes


def taxonomy_from_structure(notes: list[dict]) -> tuple[list[dict], str]:
    """Without a model, the person's own tags or folders are the most honest grouping."""
    n = max(1, len(notes))
    tag_count = Counter(t for note in notes for t in note["tags"])
    folder_count = Counter(note["folder"] for note in notes if note["folder"])
    if sum(1 for x in notes if x["tags"]) / n >= 0.4 and len(tag_count) >= 2:
        basis, key_of, counts = "tags", (lambda x: [f"tag:{t}" for t in x["tags"]]), tag_count
        prefix = "tag:"
    elif sum(1 for x in notes if x["folder"]) / n >= 0.4 and len(folder_count) >= 2:
        basis, key_of, counts = "folders", (lambda x: [f"folder:{x['folder']}"] if x["folder"] else []), folder_count
        prefix = "folder:"
    else:
        themes = _taxonomy_from_words(notes)
        if themes:
            return themes, "words"
        years = Counter(x["date"][:4] for x in notes if x["date"])
        basis, key_of, counts = "years", (lambda x: [f"year:{x['date'][:4]}"] if x["date"] else []), years
        prefix = "year:"
    themes = []
    for value, count in counts.most_common(6):
        if count < 2 and len(themes) >= 2:
            break
        members = [x for x in notes if f"{prefix}{value}" in key_of(x)]
        sub = Counter(t for x in members for t in x["tags"] if f"tag:{t}" != f"{prefix}{value}")
        threads = [{"name": _title(t), "about": "", "key": f"tag:{t}"} for t, c in sub.most_common(4) if c >= 2]
        threads.append({"name": "Other", "about": "", "key": "*"})
        label = value if basis == "years" else _title(value)
        themes.append({"name": label, "about": f"Grouped by your {basis[:-1]} “{value}”.",
                       "key": f"{prefix}{value}", "threads": threads})
    return themes, basis


_NOISE = re.compile(r"https?://\S+|!?\[\[[^\]]*\]\]|\]\([^)]*\)|`[^`]*`")


def _note_words(note: dict) -> Counter:
    text = _NOISE.sub(" ", note["title"] + " " + note["title"] + " " + note["text"][:4000]).lower()
    words = Counter(w for w in re.findall(r"[a-z][a-z']{3,}", text) if w not in _STOP)
    for w in list(words):  # fold simple plurals into their singular
        if w.endswith("s") and w[:-1] in words:
            words[w[:-1]] += words.pop(w)
    return words


def _taxonomy_from_words(notes: list[dict]) -> list[dict]:
    """Themes from distinctive words: common enough to gather several notes, rare enough
    to mean something. Overlapping candidates are skipped so themes stay distinct."""
    if len(notes) < 8:
        return []
    words = {n["id"]: _note_words(n) for n in notes}
    df = Counter(w for c in words.values() for w in c)
    cap = max(4, int(0.45 * len(notes)))
    docs_of = {w: {i for i, c in words.items() if w in c} for w, d in df.items() if 3 <= d <= cap}
    chosen: list[tuple[str, set]] = []
    covered: set = set()
    while len(chosen) < 7:
        # the word that brings the most notes not yet covered, without duplicating a chosen theme
        best = max((w for w, d in docs_of.items() if all(len(d & c) / len(d | c) < 0.34 for _, c in chosen)),
                   key=lambda w: (len(docs_of[w] - covered), len(docs_of[w])), default=None)
        if best is None or len(docs_of[best] - covered) < 2:
            break
        chosen.append((best, docs_of.pop(best)))
        covered |= chosen[-1][1]
    if len(chosen) < 2:
        return []
    themes = []
    for w, docs in chosen:
        inner = Counter(x for i in docs for x in words[i] if x != w and df[x] <= cap)
        threads = [{"name": _title(x), "about": "", "key": f"word:{x}"} for x, c in inner.most_common(3) if c >= 2]
        threads.append({"name": "Other", "about": "", "key": "*"})
        themes.append({"name": _title(w), "about": f"Notes where you keep using the word “{w}”.", "key": f"word:{w}", "threads": threads})
    return themes


# ---------------------------------------------------------------- placement

def _item_keys(item: dict) -> set[str]:
    keys = {f"tag:{t}" for t in item.get("tags", [])}
    if item.get("folder"):
        keys.add(f"folder:{item['folder']}")
    if item.get("date"):
        keys.add(f"year:{item['date'][:4]}")
    return keys


def place_by_structure(items: list[dict], taxonomy: list[dict]) -> dict:
    out = {}
    for item in items:
        keys = _item_keys(item)
        if any(t.get("key", "").startswith("word:") for t in taxonomy):
            counts = _note_words(item)
            keys |= {f"word:{w}" for w in counts}
            # the theme word this note uses most decides where it lives
            ranked = sorted(taxonomy, key=lambda t: -counts.get(t["key"][5:], 0))
            theme = ranked[0] if counts.get(ranked[0]["key"][5:], 0) else None
            if theme is None:
                continue
            thread = next((th for th in theme["threads"] if th.get("key") in keys), theme["threads"][-1])
            out[item["id"]] = {"theme": theme["name"], "thread": thread["name"], "also": None}
            continue
        theme = next((t for t in taxonomy if t.get("key") in keys), None)
        if theme is None:
            continue
        thread = next((th for th in theme["threads"] if th.get("key") in keys), theme["threads"][-1])
        out[item["id"]] = {"theme": theme["name"], "thread": thread["name"], "also": None}
    return out


def _item_text(item: dict) -> str:
    if item["kind"] == "book":
        return f"{item['title']} {' '.join(item.get('shelves', []))}"
    return f"{item['title']} {item['title']} {item['text'][:3000]}"


def place_by_keywords(items: list[dict], taxonomy: list[dict]) -> dict:
    """Word overlap with theme and thread descriptions; the fallback when no model answers."""
    out = {}
    for item in items:
        words = _tokens(_item_text(item))
        best, best_score = None, 0
        for theme in taxonomy:
            base = len(words & _tokens(theme["name"] + " " + theme["about"]))
            for th in theme["threads"]:
                score = base + 2 * len(words & _tokens(th["name"] + " " + th["about"]))
                if score > best_score:
                    best, best_score = (theme["name"], th["name"]), score
        if best:
            out[item["id"]] = {"theme": best[0], "thread": best[1], "also": None}
    return out


def _tree_lines(taxonomy: list[dict]) -> str:
    out = []
    for t in taxonomy:
        out.append(f"{t['name']}: {t['about']}")
        out += [f"  - {th['name']}: {th['about']}" for th in t["threads"]]
    return "\n".join(out)


def _validate(entry: dict, taxonomy: list[dict]) -> dict | None:
    by_name = {t["name"].lower(): t for t in taxonomy}
    theme = by_name.get(str(entry.get("theme") or "").strip().lower())
    if theme is None:
        return None
    want = str(entry.get("thread") or "").strip().lower()
    thread = next((th for th in theme["threads"] if th["name"].lower() == want), theme["threads"][0])
    also = by_name.get(str(entry.get("also") or "").strip().lower())
    return {"theme": theme["name"], "thread": thread["name"],
            "also": also["name"] if also and also is not theme else None}


def place_with_model(model: Model, items: list[dict], taxonomy: list[dict], cache: dict,
                     progress=lambda done, total: None) -> tuple[dict, list[str]]:
    """Ask the model in batches; cached answers are reused so re-growing is cheap and stable."""
    out, todo, warnings = {}, [], []
    for item in items:
        hit = cache.get(item["_hash"])
        if hit is not None:
            out[item["id"]] = hit
        else:
            todo.append(item)
    tree = _tree_lines(taxonomy)
    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        lines = []
        for it in batch:
            if it["kind"] == "book":
                lines.append(f"{it['id']} | book | {it['title']} by {it['author']}")
            else:
                lines.append(f"{it['id']} | note | {it['title']} | {_snippet(it['text'], 280)}")
        try:
            reply = model.chat_json(PLACE_SYSTEM, f"TREE\n{tree}\n\nITEMS\n" + "\n".join(lines))
            answers = {str(e.get("id")): e for e in reply.get("place", []) if isinstance(e, dict)}
        except ModelError as e:
            warnings.append(str(e))
            answers = {}
        fallback = place_by_keywords([it for it in batch if it["id"] not in answers], taxonomy)
        for it in batch:
            placed = _validate(answers[it["id"]], taxonomy) if it["id"] in answers else fallback.get(it["id"])
            if it["id"] in answers:
                cache[it["_hash"]] = placed  # remember model answers only, including "fits nowhere"
            if placed:
                out[it["id"]] = placed
        progress(min(start + BATCH, len(todo)), len(todo))
    return out, warnings


# ---------------------------------------------------------------- signals

def build(notes: list[dict], books: list[dict], taxonomy: list[dict], placements: dict,
          today: str, meta: dict) -> dict:
    items = {}
    for x in notes + books:
        p = placements.get(x["id"]) or {}
        entry = {"kind": x["kind"], "title": x["title"], "date": x.get("date", ""),
                 "theme": p.get("theme"), "thread": p.get("thread"), "also": p.get("also")}
        if x["kind"] == "note":
            entry.update(snippet=_snippet(x["text"], 260), tags=x["tags"][:8], url=x.get("url", ""), path=x.get("path", ""),
                         blyg_id=x.get("blyg_id", ""))
        else:
            entry.update(author=x["author"], shelf=x["shelf"], rating=x["rating"])
        items[x["id"]] = entry

    themes = []
    for i, t in enumerate(taxonomy):
        threads = []
        for th in t["threads"]:
            ids = [k for k, v in items.items() if v["theme"] == t["name"] and v["thread"] == th["name"]]
            note_ids = sorted((k for k in ids if items[k]["kind"] == "note"), key=lambda k: items[k]["date"], reverse=True)
            book_ids = [k for k in ids if items[k]["kind"] == "book"]
            if not note_ids and not book_ids and th.get("key"):  # an empty grouping says nothing
                continue
            threads.append({"name": th["name"], "about": th["about"], "notes": note_ids, "books": book_ids,
                            "momentum": momentum([items[k]["date"] for k in note_ids], today)})
        note_ids = [k for th in threads for k in th["notes"]]
        book_ids = [k for th in threads for k in th["books"]]
        if not note_ids and not book_ids and t.get("key"):
            continue
        dates = [items[k]["date"] for k in note_ids]
        read = sum(1 for k in book_ids if items[k]["shelf"] == "read")
        to_read = [k for k in book_ids if items[k]["shelf"] == "to-read"]
        recent = sum(1 for d in dates if (age := _days(d, today)) is not None and age <= ACTIVE_DAYS)
        balance = None
        if read >= 3 and len(note_ids) <= read // 2:
            balance = "reading-not-writing"
        elif len(note_ids) >= 6 and read == 0 and any(b["shelf"] == "read" for b in books):
            balance = "writing-not-reading"
        themes.append({"name": t["name"], "about": t["about"], "color": PALETTE[i % len(PALETTE)],
                       "threads": threads, "notes": len(note_ids), "books_read": read, "to_read": to_read,
                       "recent": recent, "last": max(dates) if dates else "", "momentum": momentum(dates, today),
                       "balance": balance})

    # bridges: items that span two themes, plus links that cross from one theme to another
    by_title = {n["title"].lower(): n["id"] for n in notes}
    by_blyg = {n["blyg_id"]: n["id"] for n in notes if n.get("blyg_id")}
    pairs: dict = defaultdict(set)
    for k, v in items.items():
        if v["theme"] and v["also"]:
            pairs[tuple(sorted((v["theme"], v["also"])))].add(k)
    for n in notes:
        a = items[n["id"]]["theme"]
        for link in n["links"]:
            other = by_title.get(link) or by_blyg.get(link)
            b = items.get(other, {}).get("theme") if other else None
            if a and b and a != b:
                pairs[tuple(sorted((a, b)))].update({n["id"], other})
    bridges = sorted(({"a": a, "b": b, "count": len(ids), "items": sorted(ids)[:6]} for (a, b), ids in pairs.items()),
                     key=lambda x: -x["count"])

    # voices: other blygs this writing quotes or answers, and where in the tree it does
    found: dict = {}
    for n in notes:
        theme = items[n["id"]]["theme"]
        for q in n.get("quotes", []):
            host = q["origin"].split("//")[-1].strip("/")
            v = found.setdefault(q["origin"], {"origin": q["origin"], "source": q["source"] or host, "count": 0,
                                               "themes": Counter(), "items": []})
            v["count"] += 1
            v["items"].append(n["id"])
            if theme:
                v["themes"][theme] += 1
    voices = sorted(found.values(), key=lambda v: -v["count"])[:12]
    for v in voices:
        v["themes"] = dict(v["themes"].most_common())
        v["items"] = sorted(set(v["items"]))[:8]

    # read next: only books already on the to-read shelf, where current writing outpaces reading
    candidates = []
    for t in themes:
        weight = t["notes"] / (1 + t["books_read"]) * MOMENTUM_WEIGHT[t["momentum"]]
        for k in t["to_read"]:
            candidates.append((weight, t["recent"], k, t))
    candidates.sort(key=lambda c: (-c[0], -c[1]))
    read_next = [{"book": k, "theme": t["name"],
                  "reason": f"{t['notes']} notes on {t['name']}, {t['books_read']} book{'s' if t['books_read'] != 1 else ''} read"}
                 for _, _, k, t in candidates[:5]]

    unplaced = [k for k, v in items.items() if not v["theme"]]
    payload = {
        "meta": {**meta, "today": today},
        "counts": {"notes": len(notes), "books": len(books), "themes": len(themes),
                   "threads": sum(len(t["threads"]) for t in themes), "unplaced": len(unplaced)},
        "themes": themes, "items": items, "bridges": bridges[:12], "voices": voices, "read_next": read_next,
        "unplaced": unplaced,
    }
    payload["observations"] = observations(payload)
    return payload


def _month(day: str) -> str:
    try:
        return Date.fromisoformat(day).strftime("%B %Y")
    except ValueError:
        return day


def observations(p: dict) -> list[dict]:
    """A handful of plain statements, each one traceable to the counts above."""
    out = []
    themes = [t for t in p["themes"] if t["notes"]]
    total = sum(t["notes"] for t in themes)
    if themes and total:
        big = max(themes, key=lambda t: t["notes"])
        out.append({"text": f"{big['name']} holds {round(100 * big['notes'] / total)}% of your writing ({big['notes']} of {total} notes).",
                    "focus": {"theme": big["name"]}})
        live = max(themes, key=lambda t: t["recent"])
        if live["recent"] >= 2:
            out.append({"text": f"Your current focus is {live['name']}: {live['recent']} notes in the last {ACTIVE_DAYS} days.",
                        "focus": {"theme": live["name"]}})
        quiet = [t for t in themes if t["momentum"] == "dormant" and t["notes"] >= 3]
        if quiet:
            q = max(quiet, key=lambda t: t["notes"])
            out.append({"text": f"{q['name']} has gone quiet: {q['notes']} notes, the last in {_month(q['last'])}.",
                        "focus": {"theme": q["name"]}})
    if p.get("voices"):
        v = p["voices"][0]
        where = next(iter(v["themes"]), "")
        n = len(p["voices"])
        out.append({"text": f"You quote {n} other blyg{'s' if n != 1 else ''}; most often {v['source']}"
                            + (f", in {where}." if where else "."), "focus": {"voice": v["origin"]}})
    if p["bridges"]:
        b = p["bridges"][0]
        out.append({"text": f"{b['a']} and {b['b']} meet in {b['count']} notes.", "focus": {"bridge": [b["a"], b["b"]]}})
    for t in p["themes"]:
        if t["balance"] == "reading-not-writing":
            out.append({"text": f"You have read {t['books_read']} books on {t['name']} but written {t['notes']} note{'s' if t['notes'] != 1 else ''} about it.",
                        "focus": {"theme": t["name"]}})
            break
        if t["balance"] == "writing-not-reading":
            out.append({"text": f"{t['name']} has {t['notes']} notes and no books read on it yet.", "focus": {"theme": t["name"]}})
            break
    if p["read_next"]:
        r = p["read_next"][0]
        out.append({"text": f"Next from your to-read shelf: {p['items'][r['book']]['title']}, for {r['theme']}.",
                    "focus": {"item": r["book"]}})
    total_items = max(1, len(p["items"]))
    if len(p["unplaced"]) / total_items >= 0.05:
        out.append({"text": f"{len(p['unplaced'])} items did not fit any theme. Rethinking the themes may help.",
                    "focus": {}})
    return out


# ---------------------------------------------------------------- the whole run

def grow(library: dict, model: Model, store, today: str, *, rethink: bool = False,
         progress=lambda stage, done=0, total=0: None) -> dict:
    """store: object with load(name, default) / save(name, data) for json state."""
    notes, books = library.get("notes", []), library.get("books", [])
    if not notes and not books:
        raise ValueError("Add some notes or a reading list first.")
    for x in notes + books:
        x["_hash"] = _digest(x["kind"], x["title"], x.get("text", "")[:4000], x.get("author", ""))

    saved = store.load("taxonomy", {})
    warnings: list[str] = []
    progress("Finding your themes")
    if library.get("sample"):
        taxonomy, basis = clean_taxonomy(library["sample_themes"]), "sample"
    elif saved.get("themes") and not rethink and not (saved.get("basis") != "model" and model.available):
        taxonomy, basis = saved["themes"], saved["basis"]
    elif model.available:
        taxonomy, basis = taxonomy_from_model(model, notes, books), "model"
    else:
        taxonomy, basis = taxonomy_from_structure(notes)
    store.save("taxonomy", {"themes": taxonomy, "basis": basis})

    items = notes + books
    progress("Placing notes and books", 0, len(items))
    if basis == "model" and model.available:
        cache_all = store.load("placements", {})
        tax_hash = _digest(json.dumps(taxonomy, sort_keys=True))
        cache = cache_all.setdefault(tax_hash, {})
        placements, warnings = place_with_model(model, items, taxonomy, cache,
                                                lambda d, t: progress("Placing notes and books", d, t))
        store.save("placements", {tax_hash: cache})
    elif basis in ("tags", "folders", "years", "words"):
        placements = place_by_structure(notes, taxonomy)
        placements.update(place_by_keywords(books, taxonomy))
    else:
        placements = place_by_keywords(items, taxonomy)

    progress("Measuring")
    payload = build(notes, books, taxonomy, placements, today,
                    {"basis": basis, "model": model.label if basis == "model" else "", "warnings": warnings[:5]})
    store.save("grove", payload)
    return payload
