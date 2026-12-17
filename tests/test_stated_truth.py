"""Stated-truth fixes (Router live evidence 2026-12-17): requires_key
means calling needs a key; keyless claims need a real keyless probe."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import verifier  # noqa: E402
from src.adapters.registry import build_adapters  # noqa: E402


class TestRequiresKeyTruth(unittest.TestCase):
    def test_only_true_keyless_providers_state_no_key(self):
        keyless = {a.spec.provider_id for a in build_adapters()
                   if not a.spec.requires_key}
        self.assertEqual(keyless, {"kilo", "llm7"})

    def test_catalog_sync_adapters_still_configured_without_key(self):
        for adapter in build_adapters():
            if adapter.spec.keyless_fallback:
                self.assertTrue(adapter.configured(),
                                adapter.spec.provider_id)


class TestKeylessChatProbe(unittest.TestCase):
    def _run(self, chat_status, listed=None):
        endpoint = {
            "name": "Pollinations Text",
            "base_url": "https://text.pollinations.ai/openai",
            "check_url": "https://text.pollinations.ai/models",
            "models": ["openai", "mistral"],
        }
        catalog = {"provider_models": [], "keyless_endpoints": [endpoint]}
        state = {"strikes": {}}
        get_resp = mock.Mock(status_code=200)
        get_resp.json.return_value = listed or []
        post_resp = mock.Mock(status_code=chat_status)
        with mock.patch.object(verifier.requests, "get",
                               return_value=get_resp), \
                mock.patch.object(verifier.requests, "post",
                                  return_value=post_resp):
            out, _ = verifier.reverify_catalog(catalog, state, None)
        return out, state

    def test_dead_models_strike_out_after_max(self):
        out, state = self._run(404)
        # First sweep: strikes recorded, models kept until MAX_STRIKES.
        self.assertEqual(state["strikes"].get(
            "keyless:Pollinations Text:openai"), 1)
        for _ in range(2):
            out, state = self._run(404)
            # fresh state each call in this harness; check via direct loop below
        # Direct: three failing sweeps on shared state remove the models.
        endpoint = {
            "name": "Pollinations Text",
            "base_url": "https://text.pollinations.ai/openai",
            "check_url": "https://text.pollinations.ai/models",
            "models": ["openai"],
        }
        catalog = {"provider_models": [], "keyless_endpoints": [endpoint]}
        state = {"strikes": {}}
        get_resp = mock.Mock(status_code=200)
        get_resp.json.return_value = []
        with mock.patch.object(verifier.requests, "get",
                               return_value=get_resp), \
                mock.patch.object(verifier.requests, "post",
                                  return_value=mock.Mock(status_code=404)):
            for _ in range(3):
                catalog, _ = verifier.reverify_catalog(catalog, state, None)
        self.assertEqual(catalog["keyless_endpoints"][0]["models"], [])

    def test_quota_429_counts_alive(self):
        out, state = self._run(429)
        self.assertEqual(out["keyless_endpoints"][0]["models"],
                         ["openai", "mistral"])

    def test_model_list_refreshes_from_check_payload(self):
        out, _ = self._run(200, listed=[
            {"name": "openai-fast", "tier": "anonymous"},
            {"name": "paid-model", "tier": "seed"},
        ])
        self.assertEqual(out["keyless_endpoints"][0]["models"],
                         ["openai-fast"])


if __name__ == "__main__":
    unittest.main()
