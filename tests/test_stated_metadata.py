"""Stated-metadata harvest (2026-12-18): context/tools/vision that provider
catalog payloads already state must reach the catalog, not be discarded
as 0/None by the Offer/Cloudflare adapters.

Fixtures use the exact payload shapes read live on 2026-12-18 from the
public AiHubMix (49 free rows) and Cerebras (3 rows) catalogs. Nothing is
ever inferred from a model name.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi
from src.adapters.offers import AiHubMixAdapter, CerebrasAdapter
from src.adapters.openai_compat import stated_metadata
from src.adapters.wave1 import _cloudflare_stated


class StatedMetadataShapes(unittest.TestCase):
    def test_aihubmix_shape(self):
        raw = {"model_id": "x-free", "context_length": 262144,
               "tool_call": True, "input_modalities": "text,image"}
        self.assertEqual(stated_metadata(raw, "x-free"), {
            "id": "x-free", "context_length": 262144,
            "supports_tools": True, "supports_vision": True})

    def test_aihubmix_unstated_stays_honest(self):
        raw = {"model_id": "glm-5.3-free", "context_length": 0,
               "tool_call": None, "input_modalities": "text"}
        meta = stated_metadata(raw, "glm-5.3-free")
        self.assertEqual(meta["context_length"], 0)
        self.assertIsNone(meta["supports_tools"])
        self.assertIs(meta["supports_vision"], False)  # stated text-only

    def test_cerebras_shape(self):
        raw = {"id": "inkling-2-small",
               "architecture": {"modality": "text+vision"},
               "capabilities": {"vision": True, "tools": True,
                                "function_calling": True},
               "limits": {"max_context_length": 262144},
               "supported_parameters": {"temperature": True}}
        self.assertEqual(stated_metadata(raw, "inkling-2-small"), {
            "id": "inkling-2-small", "context_length": 262144,
            "supports_tools": True, "supports_vision": True})

    def test_cerebras_text_only(self):
        raw = {"id": "gpt-oss-120b",
               "architecture": {"modality": "text"},
               "capabilities": {"vision": False, "tools": True},
               "limits": {"max_context_length": 131072}}
        meta = stated_metadata(raw, "gpt-oss-120b")
        self.assertIs(meta["supports_vision"], False)
        self.assertEqual(meta["context_length"], 131072)

    def test_bare_row_and_name_never_guessed(self):
        meta = stated_metadata({"id": "some-vl-model"}, "some-vl-model")
        self.assertEqual(meta["context_length"], 0)
        self.assertIsNone(meta["supports_tools"])
        self.assertIsNone(meta["supports_vision"])

    def test_openrouter_list_absence_is_stated_false(self):
        meta = stated_metadata(
            {"id": "a/b:free", "context_length": 131072,
             "supported_parameters": ["temperature"],
             "architecture": {"input_modalities": ["text"]}}, "a/b:free")
        self.assertIs(meta["supports_tools"], False)
        self.assertIs(meta["supports_vision"], False)


class OfferDiscoveryHarvest(unittest.TestCase):
    def test_aihubmix_discover_carries_stated(self):
        adapter = AiHubMixAdapter()
        adapter.get_json = lambda url, key=None: (200, {"data": [
            {"model_id": "x-free", "context_length": 131072,
             "tool_call": True, "input_modalities": "text,image",
             "pricing": {"input": 0, "output": 0}},
            {"model_id": "paid", "context_length": 131072,
             "pricing": {"input": 1, "output": 2}},
        ]})
        discovered = adapter.discover()
        self.assertEqual(len(discovered), 1)
        self.assertEqual(discovered[0]["context_length"], 131072)
        self.assertIs(discovered[0]["supports_vision"], True)

    def test_cerebras_discover_carries_stated(self):
        adapter = CerebrasAdapter()
        adapter.get_json = lambda url, key=None: (200, {"data": [
            {"id": "gpt-oss-120b", "architecture": {"modality": "text"},
             "capabilities": {"vision": False, "tools": True},
             "limits": {"max_context_length": 131072}},
        ]})
        discovered = adapter.discover()
        self.assertEqual(discovered[0]["context_length"], 131072)
        self.assertIs(discovered[0]["supports_tools"], True)
        self.assertIs(discovered[0]["supports_vision"], False)


class CloudflareStated(unittest.TestCase):
    def test_properties_list(self):
        item = {"name": "@cf/x/y", "properties": [
            {"property_id": "context_window", "value": "131072"},
            {"property_id": "function_calling", "value": "true"},
        ]}
        self.assertEqual(_cloudflare_stated(item), {
            "context_length": 131072, "supports_tools": True,
            "supports_vision": None})

    def test_absent_properties_stay_unstated(self):
        self.assertEqual(_cloudflare_stated({"name": "@cf/x/y"}), {
            "context_length": 0, "supports_tools": None,
            "supports_vision": None})


class CarryStated(unittest.TestCase):
    def test_fresh_stated_wins_old_is_fallback(self):
        fresh = {"context_length": 262144, "supports_tools": None,
                 "supports_vision": False}
        old = {"context_length": 131072, "supports_tools": True,
               "supports_vision": True}
        multi._carry_stated(fresh, old)
        self.assertEqual(fresh["context_length"], 262144)  # fresh wins
        self.assertIs(fresh["supports_tools"], True)       # fallback
        self.assertIs(fresh["supports_vision"], False)     # fresh wins


if __name__ == "__main__":
    unittest.main()
