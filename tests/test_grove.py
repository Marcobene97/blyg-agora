import http.client
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from grove import grow as G
from grove import library
from grove.brain import Model, parse_json
from grove.server import App, make_handler


class Store:
    def __init__(self):
        self.data = {}

    def load(self, name, default):
        return self.data.get(name, default)

    def save(self, name, data):
        self.data[name] = data


def note(path, text, **meta):
    front = "".join(f"{k}: {v}\n" for k, v in meta.items())
    return {"path": path, "text": f"---\n{front}---\n{text}" if meta else text}


class LibraryTest(unittest.TestCase):
    def test_frontmatter_tags_links_and_folder(self):
        n = library.parse_notes([note("vault/ideas/Bets.md", "Odds matter more than plans. See [[Second note]] #risk",
                                      title="Bets", date="2026-03-01", tags="[decisions, Uncertainty]")])[0]
        self.assertEqual(n["title"], "Bets")
        self.assertEqual(n["date"], "2026-03-01")
        self.assertEqual(n["tags"], ["decisions", "risk", "uncertainty"])
        self.assertEqual(n["links"], ["second note"])
        self.assertEqual(n["folder"], "ideas")

    def test_logseq_properties_and_journal_titles(self):
        page = library.parse_notes([{"path": "graph/pages/Cities.md", "text": "tags:: urbanism\n- Streets are the real public space of a town."}])[0]
        self.assertEqual(page["tags"], ["urbanism"])
        journal = library.parse_notes([{"path": "graph/journals/2026_10_05.md", "text": "- Walked across town. Benches were full."}])[0]
        self.assertEqual(journal["date"], "2026-10-05")
        self.assertEqual(journal["title"], "Walked across town.")

    def test_skips_hidden_folders_and_empty_notes(self):
        files = [{"path": "v/.obsidian/x.md", "text": "a long enough body of text here"},
                 {"path": "v/tiny.md", "text": "hi"}, {"path": "v/pic.png", "text": "x" * 50}]
        self.assertEqual(library.parse_notes(files), [])

    def test_goodreads(self):
        csv_text = ("Book Id,Title,Author,My Rating,Date Read,Exclusive Shelf,Bookshelves\n"
                    "1,Walden,Henry David Thoreau,5,2026/01/02,read,craft\n"
                    "2,Invisible Cities (Series #1),Italo Calvino,0,,to-read,\n")
        books = library.parse_goodreads(csv_text)
        self.assertEqual([b["shelf"] for b in books], ["read", "to-read"])
        self.assertEqual(books[0]["date"], "2026-01-02")
        self.assertEqual(books[1]["title"], "Invisible Cities")

    def test_blyg_from_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            item_id = "7c9wk2mhq0v3xj8tn5rzfd41bg"
            (root / "items").mkdir()
            (root / "blyg.json").write_text(json.dumps({"blyg": "0.3", "title": "T", "items": "items/index.json"}))
            (root / "items/index.json").write_text(json.dumps({"items": [{"id": item_id}]}))
            (root / f"items/{item_id}.json").write_text(json.dumps({
                "id": item_id, "updated": "2026-09-01T00:00:00Z",
                "content_md": "![[1vgtgz0gq5b2c9k7d3m8r4n6xy]]\n\nStigmergy is coordination through traces.",
                "transclusions": [{"id": "1vgtgz0gq5b2c9k7d3m8r4n6xy", "version": 1, "origin": "https://other.example/",
                                   "cited": {"source": "Other blyg"}},
                                  {"id": "2jaz1wx6t3q9s4gw86qm8pk0gj", "version": 1}]}))
            notes = library.fetch_blyg(root.as_uri() + "/")
        self.assertEqual(len(notes), 1)
        n = notes[0]
        self.assertEqual(n["date"], "2026-09-01")
        self.assertEqual(n["blyg_id"], item_id)
        self.assertEqual(n["title"], "Stigmergy is coordination through traces.")  # not the quoted id
        self.assertEqual(n["links"], ["2jaz1wx6t3q9s4gw86qm8pk0gj"])  # own-origin quote
        self.assertEqual(n["quotes"], [{"origin": "https://other.example/", "source": "Other blyg"}])


class GrowTest(unittest.TestCase):
    TODAY = "2026-11-26"

    def lib(self):
        notes = library.parse_notes([
            note("v/a.md", "Probability and risk in every bet. Links [[c]].", title="a", date="2026-11-20", tags="[decisions]"),
            note("v/b.md", "A premortem review of failure and mistakes.", title="b", date="2026-11-01", tags="[decisions]"),
            note("v/c.md", "Feedback loops with delays oscillate.", title="c", date="2024-01-01", tags="[systems]"),
            note("v/d.md", "Stocks and flows and feedback in a system.", title="d", date="2024-02-01", tags="[systems]"),
        ])
        books = library.parse_goodreads("Title,Author,Exclusive Shelf,Bookshelves\nOdds,X,to-read,decisions\n")
        return notes, books

    def test_momentum(self):
        self.assertEqual(G.momentum(["2026-11-26"], self.TODAY), "active")  # written today counts as recent
        self.assertEqual(G.momentum(["2026-07-01"], self.TODAY), "cooling")
        self.assertEqual(G.momentum(["2024-01-01"], self.TODAY), "dormant")
        self.assertEqual(G.momentum([""], self.TODAY), "undated")

    def test_no_model_groups_by_tags_and_measures(self):
        notes, books = self.lib()
        store = Store()
        p = G.grow({"notes": notes, "books": books}, Model({}), store, self.TODAY)
        self.assertEqual(p["meta"]["basis"], "tags")
        by = {t["name"]: t for t in p["themes"]}
        self.assertEqual(by["Decisions"]["notes"], 2)
        self.assertEqual(by["Decisions"]["recent"], 2)
        self.assertEqual(by["Systems"]["momentum"], "dormant")
        self.assertEqual(p["bridges"][0]["count"], 2)  # the [[c]] link crosses from Decisions to Systems
        self.assertEqual(p["read_next"][0]["theme"], "Decisions")
        self.assertTrue(any("gone quiet" not in o["text"] for o in p["observations"]))

    def test_model_reply_is_validated_and_cached(self):
        notes, books = self.lib()
        taxonomy = G.clean_taxonomy({"themes": [
            {"name": "Decisions", "about": "bets", "threads": [{"name": "Risk", "about": "probability"}]},
            {"name": "Systems", "about": "loops", "threads": [{"name": "Loops", "about": "feedback"}]}]})
        calls = []

        class Fake(Model):
            @property
            def available(self):
                return True

            def chat_json(self, system, user):
                calls.append(user)
                return {"place": [{"id": notes[0]["id"], "theme": "decisions", "thread": "nope", "also": "Systems"},
                                  {"id": notes[1]["id"], "theme": "Invented", "thread": "x"}]}

        items = notes + books
        for x in items:
            x["_hash"] = x["id"]
        cache = {}
        placed, _ = G.place_with_model(Fake({}), items, taxonomy, cache)
        self.assertEqual(placed[notes[0]["id"]], {"theme": "Decisions", "thread": "Risk", "also": "Systems"})
        self.assertNotIn(notes[1]["id"], placed)  # a theme the tree doesn't have is refused
        self.assertIn(notes[2]["id"], placed)  # not answered: falls back to word matching
        G.place_with_model(Fake({}), items, taxonomy, cache)
        self.assertEqual(len(calls), 2)  # second run only asks about what the model didn't answer

    def test_voices_count_other_blygs_per_theme(self):
        notes, books = self.lib()
        notes[0]["quotes"] = [{"origin": "https://other.example/", "source": "Other blyg"}]
        notes[1]["quotes"] = [{"origin": "https://other.example/", "source": "Other blyg"}]
        p = G.grow({"notes": notes, "books": books}, Model({}), Store(), self.TODAY)
        self.assertEqual(p["voices"][0]["count"], 2)
        self.assertEqual(p["voices"][0]["themes"], {"Decisions": 2})
        self.assertTrue(any("other blyg" in o["text"] for o in p["observations"]))

    def test_no_tags_or_folders_falls_back_to_recurring_words(self):
        texts = ["The harbour cranes moved containers all night"] * 4 + ["Sourdough needs a slow overnight ferment"] * 4
        notes = library.parse_notes([{"path": f"v/n{i}.md", "text": f"{t}, entry {i}. https://example.com/x"} for i, t in enumerate(texts)])
        themes, basis = G.taxonomy_from_structure(notes)
        self.assertEqual(basis, "words")
        names = {t["name"] for t in themes}
        self.assertTrue({"Harbour", "Sourdough"} & names or {"Cranes", "Ferment"} & names, names)
        self.assertNotIn("Https", names)

    def test_parse_json_strips_reasoning(self):
        self.assertEqual(parse_json('<think>{"x":0}</think>```json\n{"ok": true}\n```'), {"ok": True})

    def test_cloud_needs_consent(self):
        self.assertFalse(Model({"provider": "openai", "model": "m"}, "key").available)
        self.assertTrue(Model({"provider": "openai", "model": "m", "allow_cloud": True}, "key").available)
        self.assertTrue(Model({"provider": "local", "base_url": "http://127.0.0.1:1/v1", "model": "m"}).available)


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = App(Path(cls.tmp.name))
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        port = cls.httpd.server_address[1]
        cls.httpd.RequestHandlerClass = make_handler(cls.app, port)
        cls.port = port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers or {})
        r = conn.getresponse()
        return r.status, r.read()

    def test_rejects_foreign_hosts_and_unmarked_posts(self):
        self.assertEqual(self.request("GET", "/api/state", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.request("POST", "/api/reset", {}, {"Content-Type": "application/json"})[0], 403)
        status, _ = self.request("POST", "/api/reset", {}, {"X-Grove": "1", "Origin": "http://evil.example"})
        self.assertEqual(status, 403)

    def test_no_path_traversal(self):
        self.assertEqual(self.request("GET", "/../grove/server.py")[0], 404)

    def test_sample_grows_end_to_end(self):
        post = {"X-Grove": "1", "Content-Type": "application/json"}
        self.assertEqual(self.request("POST", "/api/sample", {}, post)[0], 200)
        self.assertEqual(self.request("POST", "/api/grow", {}, post)[0], 202)
        job = {}
        for _ in range(100):
            job = json.loads(self.request("GET", "/api/progress")[1])
            if not job["running"]:
                break
            threading.Event().wait(0.05)
        self.assertEqual(job["error"], "")
        grove = json.loads(self.request("GET", "/api/grove")[1])
        self.assertEqual(grove["counts"]["unplaced"], 0)
        self.assertGreaterEqual(len(grove["themes"]), 5)
        self.assertTrue(grove["observations"])


if __name__ == "__main__":
    unittest.main()
