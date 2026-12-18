import unittest
from src.model_identity import canonical_model_id


class CanonicalFoldTest(unittest.TestCase):
    def test_colon_size_tag_folds(self):
        self.assertEqual(canonical_model_id("gpt-oss:20b"), "gpt-oss-20b")
        self.assertEqual(canonical_model_id("openai/gpt-oss-20b"),
                         canonical_model_id("gpt-oss:20b"))

    def test_generic_alias_never_folds(self):
        self.assertNotEqual(canonical_model_id("bazaarlink/auto:free"),
                            canonical_model_id("kilo/auto:free"))
        self.assertEqual(canonical_model_id("auto:free"), "auto-free")

    def test_flash_families_stay_distinct(self):
        self.assertNotEqual(canonical_model_id("google/gemini-3.5-flash"),
                            canonical_model_id("deepseek/deepseek-v4.1-flash"))


if __name__ == "__main__":
    unittest.main()
