"""Stated-refresh + keyless catalog sync (2026-12-18).

Live findings behind this wave:
- Requesty /models states context_window + supports_vision +
  supports_tool_calling, but the catalog kept 0/None: stated refresh
  only ran on a due reverify probe, and supports_tool_calling was not
  a recognised shape.
- Api.Airforce /models is public (673 rows keyless) but the zero-price
  marker matched 0 rows — free rows carry official prices; the marker
  is access_tiers ["free"] on a chat model not reported down/outage.
  The provider was absent from the catalog entirely (skipped, no key).
- OrcaRouter /models is public (216 rows keyless, two -free rows);
  without a key it was skipped and a stale entry carried.
- Pollinations /models states tools/vision per model; both were
  discarded, leaving None in the catalog.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi
from src.adapters.openai_compat import stated_metadata
from src.adapters.wave2 import AirforceAdapter, OrcaRouterAdapter


class RequestyShape(unittest.TestCase):
    def test_supports_tool_calling_and_context_window(self):
        raw = {"id": "google/gemma-4-31b-it", "context_window": 262144,
               "supports_vision": True, "supports_tool_calling": True}
        self.assertEqual(stated_metadata(raw, raw["id"]), {
            "id": "google/gemma-4-31b-it", "context_length": 262144,
            "supports_tools": True, "supports_vision": True})


class StatedRefreshEverySweep(unittest.TestCase):
    def test_fresh_stated_lands_without_probe(self):
        entry = {"id": "m", "context_length": 0,
                 "supports_tools": None, "supports_vision": None}
        multi._refresh_stated_from_discovery(entry, {
            "id": "m", "context_length": 262144,
            "supports_tools": True, "supports_vision": True})
        self.assertEqual(entry["context_length"], 262144)
        self.assertIs(entry["supports_tools"], True)
        self.assertIs(entry["supports_vision"], True)

    def test_probe_measured_tools_not_overwritten_by_stated(self):
        entry = {"id": "m", "context_length": 131072,
                 "supports_tools": False, "supports_vision": None}
        multi._refresh_stated_from_discovery(entry, {
            "id": "m", "context_length": 0,
            "supports_tools": True, "supports_vision": False})
        self.assertEqual(entry["context_length"], 131072)  # unstated keeps old
        self.assertIs(entry["supports_tools"], False)      # measured wins
        self.assertIs(entry["supports_vision"], False)     # fresh stated wins


class AirforceMarker(unittest.TestCase):
    def test_free_access_chat_operational(self):
        self.assertTrue(AirforceAdapter._is_free({
            "id": "x", "supports_chat": True, "status": "stable",
            "tier": "free", "access_tiers": ["free"],
            "pricepermilliontokens": 11}))

    def test_tier_free_but_paid_only_rejected(self):
        # Live rows gpt-oss-20b / kimi-k2.7-code carried exactly this.
        self.assertFalse(AirforceAdapter._is_free({
            "id": "gpt-oss-20b", "supports_chat": True, "status": "stable",
            "tier": "free", "access_tiers": ["paid_only"]}))

    def test_outage_and_non_chat_rejected(self):
        base = {"supports_chat": True, "access_tiers": ["free"]}
        self.assertFalse(AirforceAdapter._is_free(
            {**base, "id": "a", "status": "major_outage"}))
        self.assertFalse(AirforceAdapter._is_free(
            {**base, "id": "b", "status": "down"}))
        self.assertFalse(AirforceAdapter._is_free(
            {"id": "suno-v5", "supports_chat": False,
             "status": "stable", "access_tiers": ["free"]}))

    def test_keyless_catalog_sync_configured(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            adapter = AirforceAdapter()
        self.assertTrue(adapter.configured())
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        self.assertTrue(adapter.spec.requires_key)  # calling still needs a key


class OrcaKeylessSync(unittest.TestCase):
    def test_keyless_catalog_sync_configured(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            adapter = OrcaRouterAdapter()
        self.assertTrue(adapter.configured())
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        self.assertTrue(adapter.spec.requires_key)


class PollinationsStated(unittest.TestCase):
    def test_entry_carries_stated_tools_vision(self):
        catalog = {"keyless_endpoints": [{
            "name": "Pollinations Text",
            "base_url": "https://text.pollinations.ai/openai",
            "models": ["openai-fast"],
            "model_metadata": {"openai-fast": {
                "supports_tools": True, "supports_vision": False}},
            "added_at": 1, "last_verified": 2,
        }]}
        entries = multi._keyless_provider_entries(catalog, now=3)
        model = entries[0]["models"][0]
        self.assertIs(model["supports_tools"], True)
        self.assertIs(model["supports_vision"], False)


if __name__ == "__main__":
    unittest.main()
