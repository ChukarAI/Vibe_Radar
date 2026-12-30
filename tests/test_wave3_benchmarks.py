"""Wave 3: LMArena benchmark tier/quality (2026-12-18)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.benchmarks import LMARENA_RATINGS, QUALITY_SOURCE, quality_for


class Wave3Benchmarks(unittest.TestCase):
    def test_known_models_scored(self):
        q = quality_for("glm-5.3")
        self.assertEqual(q["tier"], "strong")
        self.assertTrue(0.60 < q["quality_score"] < 0.63)
        self.assertEqual(q["quality_source"], QUALITY_SOURCE)
        self.assertEqual(quality_for("deepseek-v4-flash")["tier"], "standard")
        self.assertEqual(quality_for("gpt-oss-20b")["tier"], "weak")

    def test_unknown_stays_empty(self):
        q = quality_for("some-obscure-model-xyz")
        self.assertIsNone(q["tier"])
        self.assertIsNone(q["quality_score"])
        self.assertIsNone(q["quality_source"])

    def test_suspect_match_excluded(self):
        self.assertNotIn("mistral-medium", LMARENA_RATINGS)

    def test_scores_bounded_and_monotonic(self):
        scores = [quality_for(cid)["quality_score"] for cid in LMARENA_RATINGS]
        self.assertTrue(all(0.0 < s < 1.0 for s in scores))
        self.assertGreater(quality_for("gemini-3.8-flash")["quality_score"],
                           quality_for("qwen2.5-coder-32b-instruct")["quality_score"])


if __name__ == "__main__":
    unittest.main()


class Wave3bSupplement(unittest.TestCase):
    def test_epoch_eci_fills_lmarena_gap(self):
        from src.benchmarks import EPOCH_SOURCE
        q = quality_for("glm-5.4")  # no LMArena overall; ECI 156.66
        self.assertEqual(q["tier"], "strong")
        self.assertEqual(q["quality_source"], EPOCH_SOURCE)
        self.assertTrue(0.55 < q["quality_score"] < 0.65)
        self.assertEqual(quality_for("kimi-k2.7-code")["tier"], "standard")

    def test_lmarena_takes_precedence_over_epoch(self):
        q = quality_for("glm-5.3")  # in both sources
        self.assertEqual(q["quality_source"], QUALITY_SOURCE)

    def test_coding_and_webdev_raw_ratings(self):
        q = quality_for("glm-5.3")
        self.assertEqual(q["coding_rating"], 1521.7)
        self.assertEqual(q["webdev_rating"], 1619.9)
        self.assertIn("2026-12-28", q["coding_source"])
        self.assertIn("2026-12-29", q["webdev_source"])

    def test_webdev_only_stays_tierless(self):
        q = quality_for("ergo")  # webdev only: no tier invention
        self.assertIsNone(q["tier"])
        self.assertIsNone(q["quality_score"])
        self.assertEqual(q["webdev_rating"], 1613.0)

    def test_suspect_excluded_everywhere(self):
        from src.benchmarks import (EPOCH_ECI, LMARENA_CODING_RATINGS,
                                    LMARENA_WEBDEV_RATINGS)
        for table in (EPOCH_ECI, LMARENA_CODING_RATINGS, LMARENA_WEBDEV_RATINGS):
            self.assertNotIn("mistral-medium", table)
        self.assertTrue(all(v is None for v in quality_for("mistral-medium").values()))


class BenchmarkRefresh20261218(unittest.TestCase):
    """Snapshot refresh 2026-12-15 -> 2026-12-18 publish + alias canonicals
    that the live catalog uses but the tables missed (tier was None).
    Refreshed again 2026-12-22 to the 2026-12-20 text_style_control /
    2026-12-21 webdev publishes: every key's arena row was validated
    against the 2026-12-18 snapshot value before regenerating, max
    delta 4.3 rating points, no coverage change (mistral-medium stays
    excluded). Refreshed again 2026-12-24 to the 2026-12-23 publishes
    (both tables): every key's arena row validated against the prior
    snapshot value, ambiguous equal ratings resolved by exact model
    name, max delta 4.5 rating points, no coverage change. Refreshed
    again 2026-12-25 to the 2026-12-24 text_style_control publish
    (webdev still 2026-12-23): every key validated against the prior
    snapshot, max delta 1.2, no coverage change; the duplicate
    Qwen3.8-27B overall rows resolved to the established 40,955-vote
    entry, MiMo-V2-Flash to its Non-Thinking row. Refreshed again
    2026-12-29 to the 2026-12-28 publishes (all three tables): every
    key validated against the prior snapshot (overall max delta 3.9,
    coding 4.1, webdev 6.3), no coverage change; duplicate
    Qwen3.8-27B overall rows resolved to the established
    40,913-vote entry, dated DeepSeek-V4-Pro (High, 20260813) kept
    distinct from the bare row. Refreshed again 2026-12-30 to the
    2026-12-29 webdev publish only (text_style_control still
    2026-12-28): every webdev key validated against the prior
    snapshot, 46/63 keys changed, max delta 1.8, no coverage
    change; MiMo-V2-Flash stays on its Non-Thinking row and the
    dated DeepSeek-V4-Pro row stays distinct from MiniMax-M3.1-Flash
    despite their equal prior ratings."""

    def test_alias_canonicals_scored(self):
        for cid, sibling in (("gemma4-31b", "gemma-4-31b-it"),
                             ("deepseek-v4-pro-0813", "deepseek-v4-pro:0813"),
                             ("nemotron-3-5-lightning", "nemotron-3.5-lightning"),
                             ("nemotron-3-5-super-vl", "nemotron-3.5-super-vl"),
                             ("glm-4-7-flash", "glm-4.7-flash")):
            q, ref = quality_for(cid), quality_for(sibling)
            self.assertIsNotNone(q["tier"], cid)
            self.assertEqual(q["quality_score"], ref["quality_score"], cid)
            self.assertEqual(q["coding_rating"], ref["coding_rating"], cid)

    def test_source_dates_are_new_publish(self):
        q = quality_for("glm-5.3")
        self.assertIn("2026-12-28", q["quality_source"])


class FoldedBenchmarkKeys(unittest.TestCase):
    """canonical_id folds dot/colon to dash; snapshot tables keep their
    generated spellings, so lookup folds keys. Folding must never merge
    two different values."""

    def test_no_value_collision_when_folding(self):
        from src import benchmarks
        for table in (benchmarks.LMARENA_RATINGS, benchmarks.EPOCH_ECI,
                      benchmarks.LMARENA_CODING_RATINGS,
                      benchmarks.LMARENA_WEBDEV_RATINGS):
            folded = {}
            for k, v in table.items():
                fk = k.replace(".", "-").replace(":", "-")
                if fk in folded:
                    self.assertEqual(folded[fk], v, k)
                folded[fk] = v

    def test_dashed_canonical_scored(self):
        q = quality_for("glm-5-3")
        self.assertIsNotNone(q["tier"])
        self.assertEqual(q, quality_for("glm-5.3"))
