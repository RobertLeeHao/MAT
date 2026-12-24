import json
import unittest
from pathlib import Path

from build import build
from diff import gates


class PublicationTests(unittest.TestCase):
    def test_empty_speed_column(self):
        with self.assertRaisesRegex(ValueError, "speed"):
            build({"models": [{"id": "test"}]}, {
                "status": {"aa": {"ok": True}}, "aa": {"test": [{"effort": "low", "ii": 42, "tps": None}]}
            })

    def test_unavailable_source(self):
        with self.assertRaisesRegex(ValueError, "fetch failed"):
            build({}, {"status": {"aa": {"ok": False}}})

    def test_missing_task(self):
        snapshot = json.loads((Path(__file__).resolve().parents[1] / "v2/latest.json").read_text())
        source = {"fetched": snapshot["fetched"], "status": snapshot["sources"]}
        self.assertEqual(gates(snapshot, source), [])
        snapshot["taskProfiles"].pop()
        self.assertTrue(gates(snapshot, source))

    def test_missing_price_is_not_free(self):
        snapshot = json.loads((Path(__file__).resolve().parents[1] / "v2/latest.json").read_text())
        known = {m["id"] for m in snapshot["models"] if m.get("local") or
                 m.get("perImage") is not None or (m.get("pin") is not None and m.get("pout") is not None)}
        for profile in snapshot["taskProfiles"]:
            self.assertTrue({r["m"] for r in profile["rows"]}.issubset(known))
