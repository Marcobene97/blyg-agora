"""Unit tests for blyg-agora (stdlib unittest; no network, no LLM)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from grove import webbuild  # noqa: E402
from grove.publish import publisher  # noqa: E402
from grove.classify import classify_docs  # noqa: E402
from grove.config import Config  # noqa: E402
from grove.ids import content_hash, new_id  # noqa: E402
from grove.ingest.goodreads import ingest_goodreads  # noqa: E402
from grove.lenses import gaps, oracle, reading  # noqa: E402
from grove.model import Book, Doc  # noqa: E402
from grove.tree import Tree, UNSORTED  # noqa: E402

TREE_PAYLOAD = {
    "children": [
        {"name": "systems", "children": [{"name": "protocols"}, {"name": "tools"}]},
        {"name": "fieldnotes"},
    ]
}


def make_cfg(tmp: Path) -> Config:
    d = {
        "llm": {"base_url": "", "model": "llama3.2", "api_key_env": "NOPE", "temperature": 0.2},
        "blyg": {
            "origin": "http://example.org",
            "title": "Test Grove",
            "author_name": "Tester",
            "author_url": "http://example.org",
            "generator_url": "http://example.org/repo",
        },
        "sources": {"blyg_origins": [], "blog_dirs": [], "logseq_dir": "", "goodreads_csv": ""},
        "paths": {
            "state": str(tmp / "state"),
            "site": str(tmp / "site"),
            "blyg_out": str(tmp / "blyg-out"),
            "web": str(tmp / "web"),
        },
        "publish": {"autofill_tk": False, "stale_days": 45},
    }
    p = tmp / "config.json"
    p.write_text(json.dumps(d), encoding="utf-8")
    return Config.load(str(p))


def doc(key: str, text: str = "", path: str = UNSORTED, **kw) -> Doc:
    return Doc(
        key=key, source="blog", title=kw.get("title", key), text=text, at=kw.get("at", "2026-11-01T00:00:00Z"),
        url=None, origin=None, blyg_id=kw.get("blyg_id"), path=path,
    )


class TestIds(unittest.TestCase):
    def test_new_id_shape(self):
        for _ in range(50):
            i = new_id()
            self.assertEqual(len(i), 26)
            self.assertEqual(i, i.lower())
            self.assertTrue(all(c.isalnum() for c in i))
            self.assertFalse(set(i) & set("ilou"))  # Crockford base32: no i/l/o/u (§5.1)

    def test_content_hash(self):
        self.assertEqual(content_hash("abc"), "sha256:" + __import__("hashlib").sha256(b"abc").hexdigest())


class TestTree(unittest.TestCase):
    def test_payload_and_paths(self):
        t = Tree.from_children_payload(TREE_PAYLOAD)
        self.assertIn("systems/protocols", t.all_paths())
        self.assertEqual(t.find("systems/protocols").name, "protocols")

    def test_add_rename_remove(self):
        t = Tree.from_children_payload(TREE_PAYLOAD)
        self.assertTrue(t.add_path("reading/design"))
        self.assertIn("reading/design", t.all_paths())
        self.assertTrue(t.rename("reading/design", "craft"))
        self.assertIn("reading/craft", t.all_paths())
        self.assertTrue(t.remove_path("reading/craft"))
        self.assertNotIn("reading/craft", t.all_paths())
        self.assertFalse(t.add_path("bad name!!/x"))

    def test_web_json_counts(self):
        t = Tree.from_children_payload(TREE_PAYLOAD)
        docs = [doc("a", path="systems/protocols"), doc("b", path="systems"), doc("c", path=UNSORTED)]
        books = [Book(title="T", author="A", rating=5, shelves="design", date_read="")]
        out = t.web_json(docs, books)
        sys_node = next(n for n in out["children"] if n["name"] == "systems")
        self.assertEqual(sys_node["stats"]["docs_total"], 2)
        self.assertEqual(sys_node["stats"]["docs_own"], 1)
        proto = next(n for n in sys_node["children"] if n["name"] == "protocols")
        self.assertEqual(proto["stats"]["docs_own"], 1)


class TestClassify(unittest.TestCase):
    def test_llm_less_reuses_state(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td))
            docs = [doc("a", path="systems/protocols"), doc("brand-new")]
            state = {
                "version": 1,
                "tree": Tree.from_children_payload(TREE_PAYLOAD).to_dict(),
                "docs": [{"key": "a", "path": "systems/protocols"}],
                "books": [],
            }
            (cfg.state_dir()).mkdir(parents=True, exist_ok=True)
            (cfg.state_dir() / "state.json").write_text(json.dumps(state), encoding="utf-8")
            out = classify_docs(cfg, docs, [])
            by_key = {d["key"]: d["path"] for d in out["docs"]}
            self.assertEqual(by_key["a"], "systems/protocols")
            self.assertEqual(by_key["brand-new"], UNSORTED)


class TestLenses(unittest.TestCase):
    def test_gaps_dangling(self):
        t = Tree.from_children_payload(TREE_PAYLOAD)
        docs = [doc("a", text="look ![[abcdefghijklmnopqrstuvwxyz]]")]
        g = gaps(t, docs)
        self.assertEqual(len(g["quoted_not_written"]), 1)
        self.assertEqual(g["counts"]["dangling_refs"], 1)

    def test_reading_unassigned(self):
        t = Tree.from_children_payload(TREE_PAYLOAD)
        books = [Book(title="Piranesi", author="Clarke", rating=4, shelves="fiction", date_read="")]
        r = reading(t, books)
        self.assertEqual(len(r["unassigned"]), 1)
        self.assertEqual(r["counts"]["assigned"], 0)

    def test_oracle_bridge(self):
        t = Tree.from_children_payload(TREE_PAYLOAD)
        docs = [
            doc("a", text="the xyzzq protocol matters here", path="systems/protocols"),
            doc("b", text="xyzzq appears in my fieldnotes too", path="fieldnotes"),
        ]
        o = oracle(t, docs)
        self.assertTrue(any("xyzzq" in b["shared_terms"] for b in o["cross_branch_bridges"]))


class TestPublisher(unittest.TestCase):
    def _tree_docs(self):
        t = Tree.from_children_payload(TREE_PAYLOAD)
        docs = [doc("a", text="hello world", path="systems/protocols")]
        return t, docs

    def test_publish_roundtrip_and_versioning(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td))
            t, docs = self._tree_docs()
            payload = {
                "tree": t.web_json(docs, []),
                "gaps": gaps(t, docs),
                "reading": reading(t, []),
                "oracle": oracle(t, docs),
            }
            r1 = publisher.publish(cfg, t, docs, payload)
            out = Path(r1["out"])
            self.assertTrue((out / "blyg.json").exists())
            self.assertTrue((out / "feed.xml").exists())
            self.assertTrue((out / "items" / "index.json").exists())
            item_path = out / "items" / r1["item_id"] / f"{r1['item_id']}.json"
            self.assertTrue(item_path.exists())
            self.assertTrue((out / "items" / r1["item_id"] / "v1" / "v1.json").exists())
            self.assertTrue((out / "items" / r1["item_id"] / "index.html").exists())

            feed = (out / "feed.xml").read_text(encoding="utf-8")
            self.assertIn("blyg:manifest", feed)
            self.assertIn(f"blyg:{r1['item_id']}:v1", feed)

            r2 = publisher.publish(cfg, t, docs, payload)  # identical content
            self.assertFalse(r2["changed"])
            self.assertEqual(r2["version"], 1)

            docs2 = docs + [doc("b", text="new material", path="fieldnotes")]
            payload2 = {
                "tree": t.web_json(docs2, []),
                "gaps": gaps(t, docs2),
                "reading": reading(t, []),
                "oracle": oracle(t, docs2),
            }
            r3 = publisher.publish(cfg, t, docs2, payload2)
            self.assertTrue(r3["changed"])
            self.assertEqual(r3["version"], 2)
            self.assertEqual(r3["item_id"], r1["item_id"])

            item = json.loads((out / "items" / r1["item_id"] / f"{r1['item_id']}.json").read_text(encoding="utf-8"))
            self.assertEqual(item["content_hash"], content_hash(item["content_md"]))
            self.assertIn("content_html", item)
            self.assertNotIn("[TK]", item["content_md"])
            # spec §5 item-doc shape
            self.assertEqual(item["blyg"], "0.3")
            self.assertIn("created", item)
            self.assertIn("updated", item)
            self.assertEqual(item["media"], [])
            self.assertEqual(item["transclusions"], [])  # threads always carry it
            # spec §8 pin: reduced doc, irrevocable marker, no changelog
            pin = json.loads(
                (out / "items" / r1["item_id"] / "v1" / "v1.json").read_text(encoding="utf-8")
            )
            self.assertTrue(pin["pinned"])
            self.assertEqual(pin["blyg"], "0.3")
            self.assertNotIn("changelog", pin)
            self.assertNotIn("page", pin)

    def test_manifest_fields(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td))
            t, docs = self._tree_docs()
            payload = {"tree": t.web_json(docs, []), "gaps": gaps(t, docs), "reading": reading(t, []), "oracle": oracle(t, docs)}
            publisher.publish(cfg, t, docs, payload)
            m = json.loads((cfg.blyg_out_dir() / "blyg.json").read_text(encoding="utf-8"))
            self.assertEqual(m["blyg"], "0.3")
            self.assertEqual(m["level"], 2)
            self.assertEqual(m["items"], "items/index.json")
            self.assertNotIn("item", m)
            self.assertNotIn("pin", m)
            # archive index §6.2: objects, not bare ids
            idx = json.loads((cfg.blyg_out_dir() / "items" / "index.json").read_text(encoding="utf-8"))
            self.assertIsInstance(idx["items"][0], dict)
            self.assertIn("id", idx["items"][0])
            # feed §7: blyg: vocabulary + derived title
            feed = (cfg.blyg_out_dir() / "feed.xml").read_text(encoding="utf-8")
            self.assertIn("<blyg:level>2</blyg:level>", feed)
            self.assertIn("<blyg:id>", feed)
            self.assertIn("<blyg:item>", feed)
            self.assertIn("<title>initial publication —", feed)
            self.assertIn("<dc:creator>Tester</dc:creator>", feed)

    def test_transclusion_baking(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td))
            t = Tree.from_children_payload(TREE_PAYLOAD)
            source = doc("src", text="the deep insight", blyg_id="abcdefghijklmnopqrstuvwxyz")
            target_doc = doc("report", text="![[abcdefghijklmnopqrstuvwxyz]]\n> the deep\n\ncommentary")
            html, prov, warns = publisher.render_thread(cfg, target_doc.text, [source, target_doc])
            self.assertIn("blyg-transclusion", html)
            self.assertIn('data-blyg-id="abcdefghijklmnopqrstuvwxyz"', html)
            self.assertIn('data-blyg-version="1"', html)
            self.assertNotIn("data-blyg-origin", html)  # own-origin: origin omitted (§10.2)
            self.assertEqual(prov[0]["id"], "abcdefghijklmnopqrstuvwxyz")
            self.assertEqual(warns, [])
            # unresolvable directive: inert + warning (documented deviation)
            html2, prov2, warns2 = publisher.render_thread(cfg, "![[zzzzzzzzzzzzzzzzzzzzzzzzzz]]", [])
            self.assertIn("<code>", html2)
            self.assertEqual(prov2, [])
            self.assertEqual(len(warns2), 1)

    def test_reserved_directive_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td))
            with self.assertRaises(ValueError):
                publisher.render_thread(cfg, "![[abcdefghijklmnopqrstuvwxyz@v2]]", [])

    def test_tk_stripped_without_llm(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td))
            md, generated, fills = publisher.resolve_tk(cfg, "keep this [TK]secret instruction[/TK] end\n")
            self.assertNotIn("[TK]", md)
            self.assertNotIn("secret instruction", md)
            self.assertEqual(generated, [])
            self.assertEqual(fills, [])


class TestWebbuild(unittest.TestCase):
    def test_site_files(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_cfg(Path(td))
            t = Tree.from_children_payload(TREE_PAYLOAD)
            docs = [doc("a", text="hello", path="systems/protocols")]
            payload = {"tree": t.web_json(docs, []), "gaps": gaps(t, docs), "reading": reading(t, []), "oracle": oracle(t, docs)}
            out = webbuild.build_site(cfg, payload)
            html = Path(out["index"]).read_text(encoding="utf-8")
            data = Path(out["data"]).read_text(encoding="utf-8")
            self.assertIn("tab-map", html)
            self.assertIn("window.GROVE_DATA", data)
            self.assertIn("systems/protocols", data)


class TestDemoPipeline(unittest.TestCase):
    def test_demo_end_to_end(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as td:
            os.chdir(td)
            try:
                from grove.cli import cmd_demo

                cmd_demo(argparse_ns())
                self.assertTrue((Path(td) / "demo" / "site" / "index.html").exists())
                self.assertTrue((Path(td) / "demo" / "blyg-out" / "blyg.json").exists())
                self.assertTrue((Path(td) / "demo" / "blyg-out" / "feed.xml").exists())
            finally:
                os.chdir(cwd)


def argparse_ns():
    from types import SimpleNamespace

    return SimpleNamespace(config=None, refresh=False, tree_file=None, no_pin=False, file=None)


class TestGoodreads(unittest.TestCase):
    def test_parse(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "g.csv"
            p.write_text(
                "Title,Author,My Rating,Bookshelves,Date Read\n"
                "Piranesi,Susanna Clarke,4,fiction,2025/09/22\n",
                encoding="utf-8",
            )
            books = ingest_goodreads(str(p))
            self.assertEqual(books[0].title, "Piranesi")
            self.assertEqual(books[0].rating, 4)


if __name__ == "__main__":
    unittest.main()
