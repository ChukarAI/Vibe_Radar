"""Round C tests: Google Gemini free tier as a published provider.

The adapter reuses the extractor's GEMINI_API_KEY (Mohmmad-approved
2026-12-11: Gemini's free lineup is stable for months, so one shared
key is fine) and is canary-capped to protect that shared budget.
"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, multi  # noqa: E402
from src.adapters.registry import build_adapters  # noqa: E402
from src.adapters.wave3 import GeminiAdapter  # noqa: E402

NOW = int(time.time())

EXPECTED_IDS = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]


class TestGeminiAdapter(unittest.TestCase):
    def test_fixed_set_ids_and_context(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            adapter = GeminiAdapter()
        models = adapter.discover()
        self.assertEqual([m["id"] for m in models], EXPECTED_IDS)
        for model in models:
            self.assertEqual(model["context_length"], 1048576)

    def test_spec_is_canary_on_shared_key(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            adapter = GeminiAdapter()
        spec = adapter.spec
        self.assertEqual(spec.provider_id, "gemini")
        self.assertEqual(spec.name, "Google Gemini")
        self.assertEqual(spec.key_env, "GEMINI_API_KEY")
        self.assertEqual(spec.probe_mode, "canary")
        self.assertEqual(spec.canary_limit, 2)
        self.assertEqual(spec.base_url,
                         "https://generativelanguage.googleapis.com/v1beta/openai")
        self.assertEqual(spec.claim_url, "https://aistudio.google.com")
        self.assertEqual(spec.default_billing["offer_type"], "free_tier")
        self.assertFalse(spec.default_billing["requires_card"])
        self.assertFalse(spec.default_billing["requires_deposit"])
        # Numeric free limits unpublished in docs (2026-12-18): honest nulls.
        self.assertNotIn("rpm", spec.default_limits)
        self.assertNotIn("rpd", spec.default_limits)
        self.assertEqual(spec.default_limits["limit_source"], "reported")

    def test_trust_tier_a_and_registry(self):
        self.assertEqual(config.TRUST_TIERS["gemini"], "A")
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            adapters = build_adapters()
        gemini = [a for a in adapters if a.spec.provider_id == "gemini"]
        self.assertEqual(len(gemini), 1)
        self.assertIsInstance(gemini[0], GeminiAdapter)

    def test_unconfigured_without_key(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            adapter = GeminiAdapter()
        self.assertFalse(adapter.configured())

    def test_probe_posts_to_compat_endpoint(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            adapter = GeminiAdapter()
        calls = []

        def fake_post_chat(url, key, body, timeout=None):
            calls.append((url, body["model"]))
            return (200, {"choices": [{"message": {"content": "pong"}}],
                          "model": body["model"],
                          "usage": {"prompt_tokens": 4}},
                    120, {})

        with mock.patch.object(adapter, "post_chat", side_effect=fake_post_chat):
            result = adapter.probe("gemini-3.8-flash")
        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["echoed_model"], "gemini-3.8-flash")
        self.assertEqual(
            calls[0][0],
            "https://generativelanguage.googleapis.com/v1beta/openai/v1/chat/completions")
        self.assertEqual(calls[0][1], "gemini-3.8-flash")

    def test_canary_cap_two_probes(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}):
            adapter = GeminiAdapter()
        discovered = adapter.discover()
        self.assertEqual(len(discovered), 5)
        probes = []

        def fake_probe(model_id):
            probes.append(model_id)
            return {"outcome": "ok", "supports_tools": None, "measured_limits": {},
                    "quota": False, "latency_ms": 40, "echoed_model": model_id,
                    "prompt_tokens": 2}

        entry = {"provider_id": "gemini", "models": []}
        pstate = {"pending": [], "strikes": {}, "snapshot_taken": False,
                  "baseline_done": False, "last_canary_at": 0}
        with mock.patch.object(adapter, "probe", side_effect=fake_probe):
            multi._run_canary(adapter, entry, pstate, discovered, NOW)
        self.assertLessEqual(len(probes), 2)
        self.assertEqual(len(entry["models"]), 5)
        self.assertEqual(entry["verification_status"], "live_probed")


if __name__ == "__main__":
    unittest.main()
