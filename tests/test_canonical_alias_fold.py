"""Canonical alias fold (2026-12-30 live audit).

The benchmark tables already scored 11 provider-spelling pairs as the
identical model (duplicate keys, identical ratings), but
canonical_model_id() kept them as two canonical groups: 40 of 187
live catalog models, including both AiHubMix routes to GLM-5.3 inside
one provider (coding-glm-5.3-free + glm-5.3-free) with
canonical_siblings [] for both, so a Router fallback walk could try
the same model twice through the same provider and key, and the
portal same-model line never named the other spelling's routes
(gemma4:31b on ollama/llm7 vs gemma-4-31b-it on four providers).
Explicit alias pairs only; snapshot suffixes stay distinct.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.benchmarks import quality_for  # noqa: E402
from src.model_identity import canonical_model_id  # noqa: E402
from src.publishers import canonical_siblings  # noqa: E402

PAIRS = [
    ("coding-glm-5.3-free", "glm-5.3-free"),
    ("coding-glm-5.2-free", "glm-5.2"),
    ("coding-glm-5.3-flash-free", "glm-5.3-flash"),
    ("coding-glm-5.4-free", "glm-5.4"),
    ("coding-minimax-m3-free", "minimax-m3"),
    ("xiaomi-mimo-v2.6-flash-free", "mimo-v2.6-flash"),
    ("xiaomi-mimo-v2.6-pro-free", "mimo-v2.6-pro"),
    ("gemma4:31b", "google/gemma-4-31b-it:free"),
    ("nvidia/nemotron-3.5-lightning-30b-a3b",
     "nvidia/nemotron-3.5-lightning:free"),
    ("nvidia/nemotron-3.5-super-vl-120b-a12b",
     "nvidia/nemotron-3.5-super-vl:free"),
    ("nvidia/nemotron-3-ultra-550b-a55b:free", "nemotron-3-ultra"),
]


class CanonicalAliasFoldTest(unittest.TestCase):
    def test_spelling_pairs_fold_to_one_canonical(self):
        for a, b in PAIRS:
            self.assertEqual(canonical_model_id(a), canonical_model_id(b),
                             (a, b))

    def test_snapshot_suffixes_stay_distinct(self):
        # Different builds, deliberately not folded.
        self.assertNotEqual(canonical_model_id("glm-5.3-flash-260828"),
                            canonical_model_id("glm-5.3-flash"))
        self.assertNotEqual(canonical_model_id("deepseek-v4.1-flash-1214"),
                            canonical_model_id("deepseek-v4.1-flash"))
        self.assertNotEqual(canonical_model_id("glm-5.4-261123"),
                            canonical_model_id("glm-5.4"))

    def test_unproven_coding_spelling_keeps_own_key(self):
        # No plain counterpart is proven for these; the fold is an
        # explicit pair list, not a generic coding- prefix rule.
        self.assertEqual(canonical_model_id("coding-glm-5.1-free"),
                         "coding-glm-5-1")
        self.assertEqual(canonical_model_id("coding-minimax-m2.7-free"),
                         "coding-minimax-m2-7")

    def test_benchmark_values_unchanged_by_fold(self):
        for a, b in PAIRS:
            self.assertEqual(quality_for(canonical_model_id(a)),
                             quality_for(canonical_model_id(b)), (a, b))
            self.assertIsNotNone(
                quality_for(canonical_model_id(a))["quality_score"], a)

    def test_quality_lookup_accepts_alias_spelling(self):
        self.assertEqual(quality_for("coding-glm-5.3"),
                         quality_for("glm-5.3"))
        self.assertEqual(quality_for("gemma4:31b"),
                         quality_for("gemma-4-31b-it"))

    def test_same_provider_pair_becomes_siblings(self):
        models = [{"id": "coding-glm-5.3-free"}, {"id": "glm-5.3-free"},
                  {"id": "glm-5.3-flash-free"}]
        siblings = canonical_siblings(models)
        self.assertEqual(siblings["coding-glm-5.3-free"], ["glm-5.3-free"])
        self.assertEqual(siblings["glm-5.3-free"], ["coding-glm-5.3-free"])
        self.assertEqual(siblings["glm-5.3-flash-free"], [])


if __name__ == "__main__":
    unittest.main()
