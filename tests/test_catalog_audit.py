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
