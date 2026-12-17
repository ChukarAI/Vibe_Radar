"""Wave 2a: Router-contract probe stats + free/price + keyless objects."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi, publishers  # noqa: E402


class TestProbeStats(unittest.TestCase):
    def test_p50_and_success_rate(self):
        stats = publishers._probe_stats({
            "latency_samples": [100, 300, 200], "probe_ok": 3,
            "probe_total": 4})
        self.assertEqual(stats["latency_p50_ms"], 200)
        self.assertEqual(stats["samples"], 3)
        self.assertEqual(stats["success_rate"], 0.75)

    def test_honest_nulls_when_unmeasured(self):
        stats = publishers._probe_stats({})
        self.assertIsNone(stats["latency_p50_ms"])
        self.assertEqual(stats["samples"], 0)
        self.assertIsNone(stats["success_rate"])

    def test_refresh_accumulates_window_and_counters(self):
        entry = {"id": "m", "identity": "unknown",
                 "latency_samples": [100], "probe_ok": 1, "probe_total": 2}
        spec = mock.Mock(trust_tier="A")
        multi._refresh_from_probe(
            entry, spec,
            {"supports_tools": None, "measured_limits": {},
             "latency_ms": 300},
            now=1000)
        self.assertEqual(entry["latency_samples"], [100, 300])
        self.assertEqual(entry["probe_ok"], 2)
        self.assertEqual(entry["probe_total"], 3)


class TestFreeAndKeylessObjects(unittest.TestCase):
    def test_router_card_free_derivation(self):
        free_card = publishers._router_provider_card(
            {"provider_id": "groq", "access_section": "truly_free",
             "models": [{"id": "openai/gpt-oss-120b"}]}, {})
        self.assertIs(free_card["models"][0]["free"], True)
        self.assertEqual(free_card["models"][0]["price_micros"], 0)
        offer_card = publishers._router_provider_card(
            {"provider_id": "cerebras", "access_section": "card_or_deposit",
             "models": [{"id": "gpt-oss-120b"}]}, {})
        self.assertIs(offer_card["models"][0]["free"], False)
        self.assertIsNone(offer_card["models"][0]["price_micros"])


if __name__ == "__main__":
    unittest.main()
