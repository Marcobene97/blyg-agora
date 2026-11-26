"""Wire-shape conformance tests against blygger-spec protocol v0.3.

Every assertion cites its spec section. These encode the normative text of
docs/protocol-v0.3.md (blygger/blygger-spec).
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from grove import webbuild  # noqa: E402
from grove.publish import publisher  # noqa: E402
from grove.config import Config  # noqa: E402
from grove.ids import ALPHABET, is_valid_id, new_id  # noqa: E402
from grove.lenses import gaps, oracle, reading  # noqa: E402
from grove.model import Doc  # noqa: E402
from grove.tree import Tree  # noqa: E402
from tests.test_units import TREE_PAYLOAD, doc, make_cfg  # noqa: E402

CROCKFORD = set("0123456789abcdefghjkmnpqrstvwxyz")


def payload_for(t, docs):
    return {
        "tree": t.web_json(docs, []),
        "gaps": gaps(t, docs),
        "reading": reading(t, []),
        "oracle": oracle(t, docs),
    }


class TestIds(unittest.TestCase):
    """§5.1: 26 chars, lowercase Crockford base32, 128 CSPRNG bits."""

    def test_new_id_is_crockford(self):
        for _ in range(200):
            i = new_id()
            self.assertEqual(len(i), 26)
            self.assertTrue(set(i) <= CROCKFORD, f"non-Crockford char in {i}")

    def test_is_valid_id_rejects_non_crockford(self):
        self.assertTrue(is_valid_id("7c9wk2mhq0v3xj8tn5rzfd41bg"))  # spec §5 example
        self.assertFalse(is_valid_id("i" * 26))
        self.assertFalse(is_valid_id("l" * 26))
        self.assertFalse(is_valid_id("o" * 26))
        self.assertFalse(is_valid_id("u" * 26))
        self.assertFalse(is_valid_id("short"))


class TestItemDoc(unittest.TestCase):
    """§3.1 + §5: version key, created/updated, reference shape."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(Path(self._td.name))
        self.t = Tree.from_children_payload(TREE_PAYLOAD)
        self.docs = [doc("a", text="hello world", path="systems/protocols")]
        self.result = publisher.publish(self.cfg, self.t, self.docs, payload_for(self.t, self.docs))
        self.item = json.loads(
            (Path(self.result["out"]) / "items" / self.result["item_id"] / f"{self.result['item_id']}.json").read_text()
        )

    def tearDown(self):
        self._td.cleanup()

    def test_version_key_is_03(self):
        # §3.1: manifests and item documents carry "blyg": "0.3" (not the ns URL)
        self.assertEqual(self.item["blyg"], "0.3")

    def test_created_updated_not_at(self):
        # §5 example: item docs carry created/updated; no top-level "at"
        self.assertIn("created", self.item)
        self.assertIn("updated", self.item)
        self.assertNotIn("at", self.item)

    def test_updated_equals_latest_changelog_at(self):
        # §5.2: "updated MUST equal the latest changelog entry's at"
        self.assertEqual(self.item["updated"], self.item["changelog"][-1]["at"])

    def test_id_is_crockford(self):
        self.assertTrue(set(self.item["id"]) <= CROCKFORD)


class TestManifestAndIndex(unittest.TestCase):
    """§6.1 manifest keys; §6.2 archive index of objects, updated-desc."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(Path(self._td.name))
        self.t = Tree.from_children_payload(TREE_PAYLOAD)
        self.docs = [doc("a", text="hello", path="systems/protocols")]
        self.out = Path(publisher.publish(self.cfg, self.t, self.docs, payload_for(self.t, self.docs))["out"])
        self.manifest = json.loads((self.out / "blyg.json").read_text())
        self.index = json.loads((self.out / "items" / "index.json").read_text())

    def tearDown(self):
        self._td.cleanup()

    def test_manifest_version_key_and_items(self):
        self.assertEqual(self.manifest["blyg"], "0.3")
        # §6.1: the manifest locates the archive index
        self.assertEqual(self.manifest["items"], "items/index.json")

    def test_index_entries_are_objects(self):
        # §6.2: entries are {id, kind, created, updated, version}, updated-desc
        self.assertTrue(self.index["items"], "index must not be empty")
        for e in self.index["items"]:
            self.assertIsInstance(e, dict)
            for key in ("id", "kind", "created", "updated", "version"):
                self.assertIn(key, e)
        updated = [e["updated"] for e in self.index["items"]]
        self.assertEqual(updated, sorted(updated, reverse=True))

    def test_generator_url_points_at_repo(self):
        # §6.1: generator_url SHOULD be the client's canonical source — check the shipped template
        example = json.loads((Path(__file__).resolve().parent.parent / "config.example.json").read_text())
        self.assertIn("blyg-agora", example["blyg"]["generator_url"])
        self.assertTrue(self.manifest.get("generator_url"))


class TestFeed(unittest.TestCase):
    """§7: per-item blyg:* elements, derived title, channel level."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(Path(self._td.name))
        self.t = Tree.from_children_payload(TREE_PAYLOAD)
        self.docs = [doc("a", text="hello", path="systems/protocols")]
        self.out = Path(publisher.publish(self.cfg, self.t, self.docs, payload_for(self.t, self.docs))["out"])
        self.feed = (self.out / "feed.xml").read_text()

    def tearDown(self):
        self._td.cleanup()

    def test_channel_level_matches_manifest(self):
        manifest = json.loads((self.out / "blyg.json").read_text())
        self.assertEqual(manifest["level"], publisher.LEVEL)
        self.assertIn(f"<blyg:level>{publisher.LEVEL}</blyg:level>", self.feed)

    def test_entry_elements(self):
        for el in ("<blyg:id>", "<blyg:kind>", "<blyg:version>", "<blyg:created>", "<blyg:item>"):
            self.assertIn(el, self.feed)
        self.assertIn("<title>", self.feed)  # §7: <title> is derived, MUST be emitted
        self.assertIn("<blyg:manifest>", self.feed)  # upgrade hook, MUST

    def test_namespace_is_permanent_uri(self):
        # §7: xmlns stays https://blygger.org/ns/0.1 across protocol versions
        self.assertIn('xmlns:blyg="https://blygger.org/ns/0.1"', self.feed)

    def test_blyg_timestamps_iso8601(self):
        # §7: blyg:* timestamps stay ISO 8601 (only pubDate/lastBuildDate are RFC 822)
        m = re.search(r"<blyg:created>([^<]+)</blyg:created>", self.feed)
        self.assertTrue(m and m.group(1).endswith("Z"))


class TestPins(unittest.TestCase):
    """§8: pins are a reduced document, not the full item doc."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(Path(self._td.name))
        self.t = Tree.from_children_payload(TREE_PAYLOAD)
        self.docs = [doc("a", text="hello", path="systems/protocols")]
        self.result = publisher.publish(self.cfg, self.t, self.docs, payload_for(self.t, self.docs))
        self.pin = json.loads(
            (Path(self.result["out"]) / "items" / self.result["item_id"] / "v1" / "v1.json").read_text()
        )

    def tearDown(self):
        self._td.cleanup()

    def test_pin_is_reduced_shape(self):
        # §8 example: blyg, id, kind, version, at, note, pinned, origin, author, content_*
        self.assertEqual(self.pin["blyg"], "0.3")
        self.assertTrue(self.pin["pinned"])
        self.assertIn("note", self.pin)
        self.assertIn("at", self.pin)
        # withheld metadata must not leak into the pin
        for key in ("changelog", "page", "created", "updated"):
            self.assertNotIn(key, self.pin)

    def test_changelog_entry_flags_pin(self):
        # §5.2: changelog metadata carries optional "pinned": true
        item = json.loads(
            (Path(self.result["out"]) / "items" / self.result["item_id"] / f"{self.result['item_id']}.json").read_text()
        )
        self.assertTrue(any(e.get("pinned") for e in item["changelog"]))


class TestGenerated(unittest.TestCase):
    """§5.7: generated[] = {sources, model, at}; blyg-tk-gen span wrapper."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(Path(self._td.name))
        self.cfg.publish.autofill_tk = True

    def tearDown(self):
        self._td.cleanup()

    def test_generated_entry_shape(self):
        class FakeLLM:
            def __init__(self, *_a, **_k):
                pass

            def available(self):
                return True

            def chat(self, _system, _instruction):
                return "Filled by the machine, first person."

        with mock.patch.object(publisher, "LLMClient", FakeLLM):
            md, generated, _fills = publisher.resolve_tk(self.cfg, "before [TK]write a line[/TK] after\n")
        self.assertNotIn("[TK]", md)
        self.assertTrue(generated, "autofill must disclose via generated[]")
        for entry in generated:
            self.assertIn("sources", entry)  # required; MAY be empty
            self.assertIsInstance(entry["sources"], list)
            self.assertNotIn("kind", entry)  # §5.7 entries are {sources, model, at} only
            self.assertNotIn("slots", entry)

    def test_generated_span_wrapped_in_html(self):
        # §5.7: renderer MUST wrap generated spans as <span class="blyg-tk-gen">…</span>
        class FakeLLM:
            def __init__(self, *_a, **_k):
                pass

            def available(self):
                return True

            def chat(self, _system, _instruction):
                return "Filled by the machine."

        with mock.patch.object(publisher, "LLMClient", FakeLLM):
            md, generated, fills = publisher.resolve_tk(self.cfg, "before [TK]write a line[/TK] after\n")
            html = publisher.wrap_generated(publisher.md_to_html(md), fills)
        self.assertIn("blyg-tk-gen", html)
        self.assertTrue(generated)


class TestTransclusions(unittest.TestCase):
    """§10.3: own-origin transclusions OMIT origin; remote refs carry it."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(Path(self._td.name))

    def tearDown(self):
        self._td.cleanup()

    def _target(self, origin):
        return Doc(key="blyg:x", source="blyg", text="quoted body", origin=origin,
                   blyg_id="7c9wk2mhq0v3xj8tn5rzfd41bg", version=2)

    def test_own_origin_transclusion_has_no_origin(self):
        for origin in ("", self.cfg.blyg.origin):
            html, entry = publisher._bake_transclusion(self.cfg, self._target(origin), None)
            self.assertNotIn("origin", entry)
            self.assertNotIn("data-blyg-origin", html)
            self.assertIn('class="blyg-transclusion"', html)

    def test_remote_transclusion_carries_origin(self):
        html, entry = publisher._bake_transclusion(self.cfg, self._target("https://other.example/blyg/"), None)
        self.assertEqual(entry["origin"], "https://other.example/blyg/")
        self.assertIn("data-blyg-origin", html)


class TestIdempotence(unittest.TestCase):
    """README promise: unchanged content republishes without a version bump.

    content_hash covers content_md (§5.1), so content_md must not embed wall-clock
    time — otherwise every run is a new version and the pin ledger fills with noise.
    """

    def test_republish_later_is_not_a_new_version(self):
        _td = tempfile.TemporaryDirectory()
        try:
            cfg = make_cfg(Path(_td.name))
            t = Tree.from_children_payload(TREE_PAYLOAD)
            docs = [doc("a", text="hello", path="systems/protocols")]
            p = payload_for(t, docs)
            with mock.patch.object(publisher, "_now", return_value="2026-11-26T10:00:00Z"):
                r1 = publisher.publish(cfg, t, docs, p)
            with mock.patch.object(publisher, "_now", return_value="2026-11-27T22:00:00Z"):
                r2 = publisher.publish(cfg, t, docs, p)
            self.assertTrue(r1["changed"])
            self.assertFalse(r2["changed"], "same content a day later must not bump the version")
            self.assertEqual(r2["version"], 1)
        finally:
            _td.cleanup()


class TestPwa(unittest.TestCase):
    """Sanity: the PWA still builds from a conformant payload."""

    def test_site_builds(self):
        _td = tempfile.TemporaryDirectory()
        try:
            cfg = make_cfg(Path(_td.name))
            t = Tree.from_children_payload(TREE_PAYLOAD)
            docs = [doc("a", text="hello", path="systems/protocols")]
            out = webbuild.build_site(cfg, payload_for(t, docs))
            self.assertTrue(Path(out["index"]).exists())
        finally:
            _td.cleanup()


if __name__ == "__main__":
    unittest.main()
