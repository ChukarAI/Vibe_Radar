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
