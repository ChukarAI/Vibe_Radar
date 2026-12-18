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


class UpstreamListedTest(unittest.TestCase):
    """Fixed ids absent from a fetched /models are stamped False so a
    delisted fixed model (typhoon-v2.1-12b-instruct) is visible in
    the catalog; a failed fetch stamps nothing (unknown, not dead)."""

    def _adapter(self, rows):
        adapter = SeaLionAdapter()
        adapter.fetch_models_payload = lambda: rows
        return adapter

    def test_stamp_true_and_false_when_rows_fetched(self):
        out = self._adapter([{"id": "m-a"}]).discover_fixed(FIXED)
        self.assertIs(out[0]["upstream_listed"], True)
        self.assertIs(out[1]["upstream_listed"], False)
        self.assertIs(out[2]["upstream_listed"], False)

    def test_no_stamp_when_fetch_empty_or_fails(self):
        out = self._adapter([]).discover_fixed(FIXED)
        self.assertNotIn("upstream_listed", out[0])
        adapter = SeaLionAdapter()

        def boom():
            raise RuntimeError("network down")

        adapter.fetch_models_payload = boom
        out = adapter.discover_fixed(FIXED)
        self.assertNotIn("upstream_listed", out[0])

    def test_stamp_flows_through_entry_refresh_and_carry(self):
        from src import multi
        adapter = SeaLionAdapter()
        entry = multi._model_entry(
            adapter.spec,
            {"id": "m-a", "context_length": 0, "upstream_listed": False},
            0)
        self.assertIs(entry["upstream_listed"], False)
        # Fresh False wins over a previous True; unknown (None) keeps it.
        entry["upstream_listed"] = True
        multi._refresh_stated_from_discovery(
            entry, {"id": "m-a", "upstream_listed": False})
        self.assertIs(entry["upstream_listed"], False)
        multi._refresh_stated_from_discovery(
            entry, {"id": "m-a", "upstream_listed": None})
        self.assertIs(entry["upstream_listed"], False)
        fresh = {"id": "m-a", "context_length": 5, "upstream_listed": None}
        multi._carry_stated(fresh, entry)
        self.assertIs(fresh["upstream_listed"], False)
