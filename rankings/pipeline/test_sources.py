"""Offline checks for the model leaderboard's old and current public formats."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import fetch
import sources


def page(*rows):
    # Next.js may split a model row across several Flight chunks.
    data = json.dumps(rows, separators=(",", ":"))
    chunks = [data[:len(data) // 2], data[len(data) // 2:]]
    return "".join(f"self.__next_f.push([1,{json.dumps(chunk)}])" for chunk in chunks)


class ArtificialAnalysis(unittest.TestCase):
    def test_release_variants_are_distinct_and_missing_values_stay_missing(self):
        base = dict(name="Example", modelCreatorName="Example",
                    intelligenceIndex=45, release={"slug": "example-1"})
        rows = sources.parse_aa(page(
            dict(base, suffix="High"),
            dict(base, suffix="High", outputSpeed=63, timeToFirstToken=1.2,
                 timeToFirstAnswerToken=4.2, intelligenceIndexTimePerTask=617,
                 scores={"humanitys-last-exam": 0, "gdpval-aa-normalized": 1350,
                         "artificial-analysis-long-context-reasoning": 0.9,
                         "terminalbench-4-0": 0.26, "terminalbench-4-1": 0.31}),
            dict(base, suffix="Low, Default Fallback", outputSpeed=0),
        ))
        reg = {"models": [{"id": "example", "aliases": {"aa": ["example-1"]}}]}
        matched, unmatched = fetch.match_aa(rows, reg)
        self.assertEqual(unmatched, [])
        self.assertEqual(len(matched["example"]), 2)
        high, low = matched["example"]
        self.assertEqual((high["effort"], low["effort"]), ("high", "low"))
        self.assertEqual((high["tps"], high["ttft"], high["ttfat"]), (63, 1.2, 4.2))
        self.assertEqual((high["hle"], high["gdpval"], high["lcr"], high["terminalBench40"]),
                         (0, 1350, 0.9, 0.26))
        self.assertIsNone(high["e2e"])
        self.assertIsNone(low["tps"])

    def test_flat_format(self):
        row, = sources.parse_aa(page(dict(name="Example (Non-reasoning)", slug="example",
                                          modelCreatorName="Example", intelligenceIndex=40,
                                          medianOutputTokensPerSecond=31, mmmuPro=0.74,
                                          intelligenceIndexIsEstimated=True)))
        self.assertEqual((row["slug"], row["effort"], row["tps"], row["mmmuPro"]),
                         ("example", "none", 31, 0.74))
        self.assertTrue(row["iiEstimated"])

    @patch("sources.get")
    def test_failed_columns_reject_new_snapshot(self, get):
        complete = dict(modelCreatorName="Example", intelligenceIndex=40,
                        price1mInputTokens=1, price1mOutputTokens=2, outputSpeed=30,
                        omniscience=0, scores={k: 0.5 for k in sources.AA_SCORES.values()})

        def load():
            get.return_value.text = page(*(dict(complete, slug=f"example-{i}") for i in range(100)))
            return sources.fetch_aa()

        self.assertEqual(len(load()["rows"]), 100)
        complete["outputSpeed"] = None
        with self.assertRaisesRegex(ValueError, "tps"):
            load()
        complete["outputSpeed"] = 30
        complete["scores"] = {}
        with self.assertRaisesRegex(ValueError, "gdpval.*hle"):
            load()

    def test_registry_does_not_conflate_versions(self):
        registry = json.loads(Path(__file__).with_name("registry.json").read_text(encoding="utf8"))
        aliases = {}
        for model in registry["models"]:
            for slug in model["aliases"].get("aa", []):
                self.assertNotIn(slug, aliases)
                aliases[slug] = model["id"]
        rows = [dict(slug=slug, name=slug, ii=42) for slug in aliases]
        matched, unmatched = fetch.match_aa(rows, registry)
        self.assertEqual(unmatched, [])
        for mid, variants in matched.items():
            self.assertTrue(all(aliases[r["slug"]] == mid for r in variants))


if __name__ == "__main__":
    unittest.main()
