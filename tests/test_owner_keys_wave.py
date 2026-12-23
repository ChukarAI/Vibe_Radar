"""Owner-key wave tests (2026-12-23).

Live findings behind this: the owner added eleven repo secrets.
BAZAARLINK_API_KEY was already wired and its 9 catalog-listed models
went live_probed. LLM7_API_KEY was wired too but invalid: the keyed
probe 401 stamped auth on gemma4:31b, a model that answers keyless,
so a keyless provider must reject a bad optional key and retry
anonymous. CEREBRAS_API_KEY / DAHLCONSOLE_API_KEY landed for two
catalog-only offers; with an owner key they live-probe (tiny ping)
while their access_section stays card_or_deposit / credits_only.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.adapters.offers import CerebrasAdapter, DahlAdapter  # noqa: E402
from src.adapters.wave1 import Llm7Adapter  # noqa: E402

OK_CHAT = {"model": "gemma4:31b",
           "choices": [{"message": {"content": "pong"}}],
           "usage": {"prompt_tokens": 2}}
AUTH = {"error": {"code": "invalid_api_key",
                  "message": "Your API key is invalid"}}


def _llm7_with_bad_key():
    with mock.patch.dict(os.environ, {"LLM7_API_KEY": "bad-key"}):
        return Llm7Adapter()


class TestKeylessBadKeyFallback(unittest.TestCase):
    def test_probe_retries_keyless_after_auth(self):
        adapter = _llm7_with_bad_key()
        calls = []

        def fake_post(url, key, body, timeout=None):
            calls.append(key)
            if key:
                return 401, AUTH, 10, {}
            if body.get("tools"):
                return 200, {"choices": [{"message": {"tool_calls": []}}]}, 10, {}
            return 200, OK_CHAT, 12, {}

        with mock.patch.object(adapter, "post_chat", side_effect=fake_post):
            result = adapter.probe("gemma4:31b")
        self.assertEqual(result["outcome"], "ok")
        self.assertTrue(adapter.key_rejected)
        self.assertIsNone(adapter.key)
        self.assertEqual(calls[0], "bad-key")
        self.assertIsNone(calls[1])

    def test_chat_once_retries_keyless_after_auth(self):
        adapter = _llm7_with_bad_key()

        def fake_post(url, key, body, timeout=None):
            if key:
                return 401, AUTH, 10, {}
            return 200, OK_CHAT, 12, {}

        with mock.patch.object(adapter, "post_chat", side_effect=fake_post):
            outcome, text, tokens, echoed = adapter.chat_once(
                "gemma4:31b", "ping")
        self.assertEqual(outcome, "ok")
        self.assertEqual(text, "pong")
        self.assertTrue(adapter.key_rejected)

    def test_models_fetch_retries_keyless_after_auth(self):
        adapter = _llm7_with_bad_key()
        payload = {"data": [{"id": "gemma4:31b", "tier": "turbo",
                             "model_type": "chat"}]}

        def fake_get(url, key=None, timeout=None, counts_for_discovery=True):
            if key:
                return 401, AUTH
            return 200, payload

        with mock.patch.object(adapter, "get_json", side_effect=fake_get):
            discovered = adapter.discover()
        self.assertEqual([m["id"] for m in discovered], ["gemma4:31b"])
        self.assertTrue(adapter.key_rejected)

    def test_valid_key_is_kept(self):
        adapter = _llm7_with_bad_key()

        def fake_post(url, key, body, timeout=None):
            if body.get("tools"):
                return 200, {"choices": [{"message": {"tool_calls": []}}]}, 10, {}
            return 200, OK_CHAT, 12, {}

        with mock.patch.object(adapter, "post_chat", side_effect=fake_post):
            result = adapter.probe("gemma4:31b")
        self.assertEqual(result["outcome"], "ok")
        self.assertFalse(adapter.key_rejected)
        self.assertEqual(adapter.key, "bad-key")


class TestOfferOwnerKeys(unittest.TestCase):
    def test_cerebras_live_with_key_section_unchanged(self):
        with mock.patch.dict(os.environ, {"CEREBRAS_API_KEY": "k"}):
            adapter = CerebrasAdapter()
        self.assertEqual(adapter.spec.probe_mode, "live")
        self.assertEqual(adapter.spec.access_section, "card_or_deposit")
        self.assertEqual(adapter.chat_url,
                         "https://api.cerebras.ai/v1/chat/completions")

    def test_cerebras_catalog_only_without_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            adapter = CerebrasAdapter()
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        self.assertEqual(adapter.spec.access_section, "card_or_deposit")

    def test_dahl_live_with_key_section_unchanged(self):
        with mock.patch.dict(os.environ, {"DAHL_API_KEY": "k"}):
            adapter = DahlAdapter()
        self.assertEqual(adapter.spec.probe_mode, "live")
        self.assertEqual(adapter.spec.access_section, "credits_only")
        self.assertEqual(
            adapter.chat_url,
            "https://inference.dahl.global/v1/chat/completions")

    def test_dahl_catalog_only_without_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            adapter = DahlAdapter()
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        self.assertEqual(adapter.spec.access_section, "credits_only")


if __name__ == "__main__":
    unittest.main()


class TestBytePlusOffer(unittest.TestCase):
    def test_marker_chat_published_llm_vlm_only(self):
        from src.adapters.offers import BytePlusAdapter
        with mock.patch.dict(os.environ, {"BYTEPLUS_API_KEY": "k"}):
            adapter = BytePlusAdapter()
        self.assertEqual(adapter.spec.access_section, "credits_only")
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        payload = {"data": [
            {"id": "seed-2-0-mini-260428", "domain": "VLM",
             "status": "Published", "context_window": 262144,
             "modalities": {"input_modalities": ["text", "image"],
                            "output_modalities": ["text"]},
             "api_supported": {"chat/completions": True}},
            {"id": "dreamina-seedance-2-6-261215", "domain": "VideoGeneration",
             "status": "Published",
             "api_supported": {"contents/generations": True}},
            {"id": "deepseek-v3-1-250821", "domain": "LLM",
             "status": "Retiring",
             "api_supported": {"chat/completions": True}},
            {"id": "skylark-embedding-vision-251215", "domain": "Embedding",
             "status": "Published", "api_supported": None},
        ]}
        with mock.patch.object(adapter, "get_json",
                               return_value=(200, payload)):
            discovered = adapter.discover()
        self.assertEqual([m["id"] for m in discovered],
                         ["seed-2-0-mini-260428"])
        self.assertEqual(discovered[0]["context_length"], 262144)
        self.assertIs(discovered[0]["supports_vision"], True)


class TestExperientialLabsOffer(unittest.TestCase):
    def test_fixed_core_set_card_gated(self):
        from src.adapters.offers import ExperientialLabsAdapter
        adapter = ExperientialLabsAdapter()
        self.assertEqual(adapter.spec.access_section, "card_or_deposit")
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        self.assertTrue(adapter.spec.default_billing["requires_card"])

        def fake_get(url, key=None, timeout=None, counts_for_discovery=True):
            slug = url.rsplit("/", 1)[-1]
            return 200, {"model": {
                "slug": slug, "context_window": 1050000,
                "input_modalities": ["text", "image"],
                "supported_params": {"tools": True}}}

        with mock.patch.object(adapter, "get_json", side_effect=fake_get):
            discovered = adapter.discover()
        self.assertEqual([m["id"] for m in discovered],
                         ["gpt-6-luna", "deepseek-v4.1-flash-1017"])
        self.assertTrue(all(m["upstream_listed"] for m in discovered))
        self.assertTrue(all(m["supports_tools"] for m in discovered))
        self.assertTrue(all(m["supports_vision"] for m in discovered))


class TestLiveProbedHonesty(unittest.TestCase):
    def test_auth_only_provider_stays_catalog_listed(self):
        # Cerebras/Dahl shape: models carried from catalog-only era,
        # first live probe auths, none has ever answered.
        import time as _time
        from src import multi
        from src.adapters.base import ProviderSpec

        class Stub:
            keys = ["k"]

            def __init__(self, spec):
                self.spec = spec
                self.chat_calls = 0

            def probe(self, model_id):
                return {"outcome": "auth", "supports_tools": None,
                        "measured_limits": {}, "quota": False,
                        "latency_ms": 5, "echoed_model": None,
                        "prompt_tokens": None, "detail": "status=402"}

            def chat_once(self, model_id, prompt, max_tokens=64):
                self.chat_calls += 1
                return "auth", "", None, None

        spec = ProviderSpec(provider_id="dahl", name="Dahl",
                            base_url="https://example.invalid/v1",
                            claim_url="https://example.invalid",
                            access_section="credits_only")
        adapter = Stub(spec)
        now = int(_time.time())
        entry = {"provider_id": "dahl", "models": [
            {"id": "m1", "context_length": 0, "supports_tools": None,
             "identity": "unknown", "probe_ok": 0, "probe_total": 0}]}
        pstate = {"pending": [], "strikes": {}, "snapshot_taken": True,
                  "baseline_done": True, "last_canary_at": 0}
        discovered = [{"id": "m1", "context_length": 0,
                       "supports_tools": None}]
        multi._run_live(adapter, entry, pstate, discovered, now, None,
                        {"remaining": 3})
        self.assertEqual(entry["verification_status"], "catalog_listed")
        self.assertEqual(adapter.chat_calls, 0)  # no identity burn on auth
