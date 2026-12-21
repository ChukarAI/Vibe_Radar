"""Catalog publish audit + stale OpenRouter summary repair (2026-12-18).

Live catalog had 4 provider_models whose summary claimed "tools: yes"
while a probe had set supports_tools=False: the summary is generated
once from /models metadata and was never refreshed when the probe
flipped the boolean.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers, verifier  # noqa: E402
from src.extractor import refresh_openrouter_text  # noqa: E402

STALE = {
    "id": "liquid/lfm-3-1.7b:free",
    "provider": "liquid",
    "model_id": "lfm-3-1.7b",
    "context_length": 262144,
    "supports_tools": False,
    "claim_url": "https://openrouter.ai/liquid/lfm-3-1.7b:free",
    "summary": ("LiquidAI: LFM3-1.7B (free) is now free on OpenRouter "
                "(262,144 ctx, tools: yes)."),
    "social_post": ("FREE on OpenRouter: liquid/lfm-3-1.7b:free - "
                    "262,144 context, tool calling supported. "
                    "https://openrouter.ai/liquid/lfm-3-1.7b:free"),
    "added_at": 1,
    "last_verified": 1,
}


class TestRefreshOpenRouterText(unittest.TestCase):
    def test_stale_tools_clause_repaired(self):
        entry = refresh_openrouter_text({**STALE})
        self.assertIn("tools: no", entry["summary"])
        self.assertIn("tool calling not supported", entry["social_post"])

    def test_context_change_repaired(self):
        entry = refresh_openrouter_text(
            {**STALE, "supports_tools": True, "context_length": 131072})
        self.assertIn("(131,072 ctx, tools: yes)", entry["summary"])
        self.assertIn("131,072 context", entry["social_post"])

    def test_unknown_tools_makes_no_claim(self):
        entry = refresh_openrouter_text({**STALE, "supports_tools": None})
        self.assertEqual(entry["summary"], STALE["summary"])

    def test_other_summaries_untouched(self):
        entry = refresh_openrouter_text(
            {**STALE, "summary": "Free tier live.", "social_post": "hi"})
        self.assertEqual(entry["summary"], "Free tier live.")
        self.assertEqual(entry["social_post"], "hi")


class TestWriteCatalogRepairsAndAudits(unittest.TestCase):
    def _write(self, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(catalog, {})
            return json.loads((docs / "catalog.json").read_text())

    def test_write_catalog_repairs_persisted_stale_summary(self):
        out = self._write({"provider_models": [{**STALE}],
                           "keyless_endpoints": [],
                           "providers_catalog": []})
        self.assertIn("tools: no", out["provider_models"][0]["summary"])
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_audit_catches_duplicates_and_price_lies(self):
        out = self._write({"provider_models": [{**STALE}],
                           "keyless_endpoints": [],
                           "providers_catalog": []})
        out["provider_models"].append(dict(out["provider_models"][0]))
        out["daily_free_chain"] = []
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("duplicate" in p for p in problems))
        self.assertTrue(any("daily_free_chain" in p for p in problems))
        out["provider_models"][0]["price_micros"] = 500
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("free but price_micros" in p for p in problems))

    def test_audit_catches_stale_summary_and_unsourced_rating(self):
        out = self._write({"provider_models": [{**STALE}],
                           "keyless_endpoints": [],
                           "providers_catalog": []})
        model = out["provider_models"][0]
        model["summary"] = STALE["summary"]  # tools: yes, boolean False
        model["coding_rating"] = 1500.0
        model["coding_source"] = None
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("summary tools clause" in p for p in problems))
        self.assertTrue(any("coding_rating without" in p for p in problems))

    def test_audit_catches_bad_upstream_listed(self):
        out = self._write({"provider_models": [{**STALE}],
                           "keyless_endpoints": [],
                           "providers_catalog": []})
        out["provider_models"][0]["upstream_listed"] = "yes"
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("upstream_listed" in p for p in problems))


class TestIdentityNotesAndCanonicalAudit(unittest.TestCase):
    """2026-12-19 live audit: TokenRouter's identity_notes repeated one
    echo-mismatch sentence three times (one append per canary)."""

    DUP = ("echoed model 'deepseek-v4.1-flash' != requested "
           "'deepseek/deepseek-v4.1-flash-1017-free'")

    def test_dedupe_identity_notes(self):
        notes = "; ".join([self.DUP] * 3)
        self.assertEqual(publishers.dedupe_identity_notes(notes), self.DUP)
        self.assertEqual(
            publishers.dedupe_identity_notes("a; b; a"), "a; b")
        self.assertIsNone(publishers.dedupe_identity_notes(None))
        self.assertIsNone(publishers.dedupe_identity_notes(""))

    def test_audit_catches_duplicate_notes_and_bad_counters(self):
        out = {"provider_models": [], "keyless_endpoints": [],
               "daily_free_chain": [],
               "providers_catalog": [{"provider_id": "tokenrouter",
                                      "models": [{
                                          "id": "deepseek/x-free",
                                          "canonical_id": "deepseek-x",
                                          "free": True, "price_micros": 0,
                                          "context_length": 0,
                                          "identity": "suspect",
                                          "identity_notes": "; ".join(
                                              [self.DUP] * 3),
                                          "probe_ok": 5, "probe_total": 3,
                                          "success_rate": 1.5,
                                      }]}]}
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("duplicate identity_notes" in p
                            for p in problems))
        self.assertTrue(any("probe counters" in p for p in problems))
        self.assertTrue(any("success_rate" in p for p in problems))

    def test_audit_catches_canonical_tier_split(self):
        def model(mid, tier, quality):
            return {"id": mid, "canonical_id": "gpt-oss-20b",
                    "free": True, "price_micros": 0, "context_length": 0,
                    "tier": tier, "quality_score": quality,
                    "quality_source": "lmarena:test@2026-12-15"}
        out = {"provider_models": [], "keyless_endpoints": [],
               "daily_free_chain": [],
               "providers_catalog": [
                   {"provider_id": "a",
                    "models": [model("gpt-oss-20b", "standard", 0.4)]},
                   {"provider_id": "b",
                    "models": [model("gpt-oss:20b", "weak", 0.4)]}]}
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("canonical gpt-oss-20b: tier" in p
                            for p in problems))

    def test_identity_phase2_notes_deduped(self):
        class Adapter:
            def chat_once(self, model_id, prompt, max_tokens=64):
                return "ok", "carbon 63 paris", 10, "other-model"
        status, notes, _ev = verifier.identity_phase2(Adapter(), "some/model", 0)
        self.assertEqual(status, "suspect")
        self.assertEqual(notes.count("echoed model"), 1)


class TestProbeFlipRefreshesText(unittest.TestCase):
    def test_reverify_flip_updates_summary(self):
        entry = {**STALE, "supports_tools": True, "last_verified": 0}
        catalog = {"provider_models": [entry], "keyless_endpoints": []}
        probe = {"outcome": "ok", "supports_tools": False,
                 "measured_limits": {}, "latency_ms": 100}
        with mock.patch.object(verifier, "probe_model", return_value=probe):
            out, _ = verifier.reverify_catalog(
                catalog, {"strikes": {}}, "key")
        kept = out["provider_models"][0]
        self.assertFalse(kept["supports_tools"])
        self.assertIn("tools: no", kept["summary"])


if __name__ == "__main__":
    unittest.main()
