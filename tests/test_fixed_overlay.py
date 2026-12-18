"""Fixed-set stated-metadata overlay (gemini/sealion/typhoon/zai/atria).

The fixed set stays authoritative; /models only fills empty fields
with provider-stated values and its shape is logged. Fetch failure
must degrade to the plain fixed set, never break discovery.
"""
import unittest
from unittest.mock import patch

from src.adapters.openai_compat import stated_metadata
from src.adapters.wave3 import GeminiAdapter, SeaLionAdapter

FIXED = [
    {"id": "m-a", "context_length": 0, "supports_tools": None},
    {"id": "m-b", "context_length": 131072, "supports_tools": None},
    {"id": "m-c", "context_length": 0, "supports_tools": None},
]


class DiscoverFixedTest(unittest.TestCase):
    def _adapter(self, rows):
        adapter = SeaLionAdapter()
        adapter.fetch_models_payload = lambda: rows
        return adapter

    def test_overlay_fills_only_empty_fields(self):
        rows = [
            {"id": "m-a", "context_length": 262144, "tools": True,
             "vision": False},
            # Stated context must NOT override the fixed entry's own.
            {"id": "m-b", "context_length": 999, "supports_tools": False},
            # Not in the fixed set: never added.
            {"id": "m-extra", "context_length": 1},
        ]
        out = self._adapter(rows).discover_fixed(FIXED)
        self.assertEqual([m["id"] for m in out], ["m-a", "m-b", "m-c"])
        self.assertEqual(out[0]["context_length"], 262144)
        self.assertIs(out[0]["supports_tools"], True)
        self.assertIs(out[0]["supports_vision"], False)
        self.assertEqual(out[1]["context_length"], 131072)
        self.assertIs(out[1]["supports_tools"], False)
        self.assertEqual(out[2]["context_length"], 0)
        self.assertIsNone(out[2]["supports_tools"])

    def test_models_prefix_id_matches(self):
        rows = [{"id": "models/m-a", "input_token_limit": 1048576}]
        out = self._adapter(rows).discover_fixed(FIXED)
        self.assertEqual(out[0]["context_length"], 1048576)

    def test_case_insensitive_id_match(self):
        rows = [{"id": "M-A", "context_length": 777}]
        out = self._adapter(rows).discover_fixed(FIXED)
        self.assertEqual(out[0]["context_length"], 777)

    def test_fetch_failure_returns_plain_fixed(self):
        adapter = SeaLionAdapter()

        def boom():
            raise RuntimeError("network down")

        adapter.fetch_models_payload = boom
        out = adapter.discover_fixed(FIXED)
        self.assertEqual([m["id"] for m in out], ["m-a", "m-b", "m-c"])
        self.assertEqual(out[0]["context_length"], 0)

    def test_empty_payload_returns_plain_fixed(self):
        out = self._adapter([]).discover_fixed(FIXED)
        self.assertEqual(len(out), 3)

    def test_fixed_entries_not_mutated(self):
        rows = [{"id": "m-a", "context_length": 5}]
        self._adapter(rows).discover_fixed(FIXED)
        self.assertEqual(FIXED[0]["context_length"], 0)


class InputTokenLimitTest(unittest.TestCase):
    def test_gemini_native_context_shape(self):
        raw = {"id": "g", "input_token_limit": 1048576}
        self.assertEqual(stated_metadata(raw, "g")["context_length"],
                         1048576)


class GeminiDiscoverTest(unittest.TestCase):
    def test_discover_uses_overlay_and_keeps_fixed_set(self):
        adapter = GeminiAdapter()
        with patch.object(adapter, "fetch_models_payload", return_value=[
                {"id": "models/gemini-3.6-flash",
                 "input_token_limit": 1048576, "vision": True}]):
            out = adapter.discover()
        self.assertEqual(len(out), len(GeminiAdapter.FIXED))
        flash = next(m for m in out if m["id"] == "gemini-3.6-flash")
        self.assertIs(flash["supports_vision"], True)


if __name__ == "__main__":
    unittest.main()
