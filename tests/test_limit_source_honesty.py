"""limit_source honesty (live audit 2026-12-23).

Four published models (zai glm-4.5-flash, llm7 gemma4:31b +
gpt-oss:20b, tokenrouter deepseek-v4.1-flash-1017-free, plus the
two llm7 keyless copies) carried limit_source="measured" with
every numeric limit null, no note and an unknown basis: a source
claim for numbers that do not exist. The shape was self-perpetuating
— the stated refresh rebuilt limits from the spec each sweep and
merge_measured_limits re-stamped "measured" from the persisted
record even though no measured numeric landed. normalize_limits now
drops a source that sources nothing, merge stamps "measured" only
when a measured numeric actually fills a gap, persisted feed deals
are healed at publish, and both audits hard-reject the shape.
Stated basis/reset/note with unpublished numbers (Gemini, AI/ML
API) keeps its source: the limits exist, the cap is unpublished.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import publishers  # noqa: E402
from src.extractor import merge_measured_limits, normalize_limits  # noqa: E402
from src.multi import _refresh_stated_model_fields  # noqa: E402


class TestNormalizeLimitsSource(unittest.TestCase):
    def test_measured_without_numeric_dropped(self):
        limits = normalize_limits({"limit_basis": "unknown",
                                   "limit_source": "measured"})
        self.assertIsNone(limits["limit_source"])

    def test_measured_with_numeric_kept(self):
        limits = normalize_limits({"rpm": 20,
                                   "limit_source": "measured"})
        self.assertEqual(limits["limit_source"], "measured")
        self.assertEqual(limits["rpm"], 20)

    def test_source_over_empty_record_dropped(self):
        for source in ("docs", "reported"):
            limits = normalize_limits({"limit_basis": "unknown",
                                       "limit_source": source})
            self.assertIsNone(limits["limit_source"], source)

    def test_stated_basis_reset_without_numbers_keeps_source(self):
        # Gemini shape: limits exist, numeric cap unpublished.
        limits = normalize_limits({
            "limit_basis": "both", "limit_source": "reported",
            "reset_window": "daily 00:00 Pacific"})
        self.assertEqual(limits["limit_source"], "reported")

    def test_note_without_numbers_keeps_source(self):
        # AI/ML API shape: the note is what the source sources.
        limits = normalize_limits({
            "limit_basis": "unknown", "limit_source": "reported",
            "limit_note": "per-model $0 promo; no per-user cap stated"})
        self.assertEqual(limits["limit_source"], "reported")

    def test_measured_with_note_but_no_numeric_still_dropped(self):
        # "measured" specifically claims header numbers.
        limits = normalize_limits({
            "limit_basis": "both", "limit_source": "measured",
            "reset_window": "daily", "limit_note": "n"})
        self.assertIsNone(limits["limit_source"])


class TestMergeMeasuredSource(unittest.TestCase):
    def test_no_numeric_lands_no_measured_stamp(self):
        merged = merge_measured_limits(
            {}, {"limit_basis": "unknown", "limit_source": "measured"})
        self.assertIsNone(merged["limit_source"])

    def test_filled_numeric_stamps_measured(self):
        merged = merge_measured_limits(
            {}, {"rpm": 30, "limit_source": "measured"})
        self.assertEqual(merged["rpm"], 30)
        self.assertEqual(merged["limit_source"], "measured")

    def test_measured_losing_to_docs_keeps_docs_source(self):
        merged = merge_measured_limits(
            {"rpm": 20, "rpd": 50, "limit_source": "docs"},
            {"rpm": 999, "limit_source": "measured"})
        self.assertEqual(merged["rpm"], 20)
        self.assertEqual(merged["limit_source"], "docs")


class TestStatedRefreshSelfHeal(unittest.TestCase):
    def test_persisted_measured_empty_heals_on_refresh(self):
        class Spec:
            default_limits = {}
            model_limits = {}
            default_billing = {}
            default_tiers = []

        entry = {"models": [{
            "id": "gemma4:31b",
            "limits": {"limit_basis": "unknown",
                       "limit_source": "measured"},
        }]}
        _refresh_stated_model_fields(entry, Spec())
        self.assertIsNone(entry["models"][0]["limits"]["limit_source"])

    def test_persisted_measured_numeric_survives_refresh(self):
        class Spec:
            default_limits = {}
            model_limits = {}
            default_billing = {}
            default_tiers = []

        entry = {"models": [{
            "id": "m",
            "limits": {"limit_basis": "requests", "rpm": 30,
                       "limit_source": "measured"},
        }]}
        _refresh_stated_model_fields(entry, Spec())
        limits = entry["models"][0]["limits"]
        self.assertEqual(limits["rpm"], 30)
        self.assertEqual(limits["limit_source"], "measured")


class TestAuditRejects(unittest.TestCase):
    def test_audit_feed_rejects_measured_without_numeric(self):
        deal = {"key": "k", "routable": False, "openrouter_id": "",
                "status": "active", "reason": None,
                "limits": {"limit_basis": "unknown",
                           "limit_source": "measured"}}
        problems = publishers.audit_feed([deal])
        self.assertTrue(any("measured" in p for p in problems),
                        problems)

    def test_repair_feed_limits_heals_persisted_deal(self):
        deal = {"key": "k", "routable": False, "openrouter_id": "",
                "category": "llm_api", "context_length": 0,
                "supports_tools": None, "supports_vision": None, "source": "",
                "social_post": "",
                "status": "expired", "reason": "expired",
                "limits": {"limit_basis": "unknown",
                           "limit_source": "measured"}}
        publishers._repair_feed_limits([deal])
        self.assertIsNone(deal["limits"]["limit_source"])
        self.assertEqual(publishers.audit_feed([deal]), [])


if __name__ == "__main__":
    unittest.main()
