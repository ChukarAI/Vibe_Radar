"""Round B tests: benchmark-aligned LLM chains, Wave 2 adapters, B.AI
promo watch, and the additive category field."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, multi, publishers  # noqa: E402
from src.adapters.base import ProviderSpec  # noqa: E402
from src.adapters.wave2 import (  # noqa: E402
    AgnesAdapter,
    AirforceAdapter,
    AtriaAdapter,
    BaiPromoWatchAdapter,
    BazaarLinkAdapter,
    ClineAdapter,
    NaraRouterAdapter,
    NovitaAdapter,
    SiliconFlowAdapter,
)

AFFILIATES = {"url_params": {}, "sponsored": []}
NOW = int(time.time())


class TestBenchmarkChains(unittest.TestCase):
    def test_gemini_chain(self):
        self.assertEqual(config.GEMINI_MODEL_CHAIN, [
            "gemini-4-hydrogen", "gemini-3.8-flash",
            "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
        ])

    def test_nvidia_chain_super_vl_first(self):
        self.assertEqual(config.NVIDIA_MODEL_CHAIN[0],
                         "nvidia/nemotron-3.5-super-vl-120b-a12b")
        self.assertEqual(config.NVIDIA_MODEL_CHAIN[1],
                         "nvidia/nemotron-3.5-lightning-30b-a3b")

    def test_mistral_chain_large_first(self):
        self.assertEqual(config.MISTRAL_MODEL_CHAIN,
                         ["mistral-large-latest", "mistral-small-latest"])

    def test_wave2_trust_tiers(self):
        self.assertEqual({k: config.TRUST_TIERS[k] for k in
                          ("novita", "cline", "siliconflow")},
                         {"novita": "A", "cline": "A", "siliconflow": "A"})
        self.assertEqual({k: config.TRUST_TIERS[k] for k in
                          ("bazaarlink", "airforce", "agnes", "nararouter",
                           "atria", "bai")},
                         {"bazaarlink": "B", "airforce": "B", "agnes": "B",
                          "nararouter": "B", "atria": "B", "bai": "B"})


class TestCategoryField(unittest.TestCase):
    def test_catalog_and_feed_carry_category(self):
        catalog = {
            "provider_models": [{
                "id": "openai/gpt-x:free", "provider": "openai", "model_id": "gpt-x",
                "deal_type": "free_tier", "context_length": 1, "supports_tools": True,
                "claim_url": "https://openrouter.ai/x", "summary": "s",
                "added_at": NOW, "last_verified": NOW,
            }],
            "keyless_endpoints": [],
            "providers_catalog": [{
                "provider_id": "groq", "name": "Groq",
                "base_url": "https://api.groq.com/openai/v1", "trust_tier": "A",
                "access_section": "truly_free", "requires_key": True,
                "claim_url": "https://console.groq.com",
                "verification_status": "live_probed",
                "models": [{
                    "id": "openai/gpt-oss-120b", "context_length": 1,
                    "supports_tools": True, "role_hint": "chat",
                    "identity": "verified", "identity_checked_at": NOW,
                    "identity_notes": None, "added_at": NOW, "last_verified": NOW,
                }],
            }],
        }
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                 mock.patch.object(config, "CATALOG_PATH", docs / "catalog.json"):
                publishers.write_catalog(catalog, AFFILIATES)
                out = json.loads((docs / "catalog.json").read_text())
        self.assertEqual(out["provider_models"][0]["category"], "llm_api")
        self.assertEqual(out["providers_catalog"][0]["category"], "llm_api")
        self.assertEqual(out["providers_catalog"][0]["models"][0]["category"], "llm_api")
        self.assertEqual(out["providers_catalog"][0]["wire_format"], "openai_compat")

        deal = {"provider": "Groq", "model_id": "gpt-oss-120b", "deal_type": "free_tier",
                "claim_url": "https://console.groq.com", "summary": "s"}
        self.assertEqual(publishers._deal_record(deal, AFFILIATES)["category"], "llm_api")


class TestWave2Markers(unittest.TestCase):
    def test_novita_per_million_zero_prices(self):
        payload = {"data": [
            {"id": "a/free", "input_token_price_per_m": 0, "output_token_price_per_m": 0},
            {"id": "b/paid", "input_token_price_per_m": 3000, "output_token_price_per_m": 12000},
        ]}
        with mock.patch.dict(os.environ, {"NOVITA_API_KEY": "k"}):
            adapter = NovitaAdapter()
        with mock.patch.object(adapter, "get_json", return_value=(200, payload)):
            self.assertEqual([m["id"] for m in adapter.discover()], ["a/free"])

    def test_bazaarlink_keyless_downgrades_to_catalog_only(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BAZAARLINK_API_KEY", None)
            adapter = BazaarLinkAdapter()
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        payload = {"data": [
            {"id": "qwen/qwen3.7-flash:free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "paid/x", "pricing": {"prompt": "1", "completion": "2"}},
        ]}
        with mock.patch.object(adapter, "get_json", return_value=(200, payload)):
            self.assertEqual([m["id"] for m in adapter.discover()],
                             ["qwen/qwen3.7-flash:free"])

    def test_bazaarlink_keyed_is_live(self):
        with mock.patch.dict(os.environ, {"BAZAARLINK_API_KEY": "k"}):
            adapter = BazaarLinkAdapter()
        self.assertEqual(adapter.spec.probe_mode, "live")

    def test_cline_uses_main_feed_not_recommended(self):
        captured = {}
        feed = {"data": [
            {"id": "qwen/qwen3:free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "paid/x", "pricing": {"prompt": "1", "completion": "1"}},
        ]}

        def fake_get(url, key=None, timeout=None):
            captured["url"] = url
            return 200, feed

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLINE_API_KEY", None)
            adapter = ClineAdapter()
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        with mock.patch.object(adapter, "get_json", side_effect=fake_get):
            ids = [m["id"] for m in adapter.discover()]
        self.assertEqual(captured["url"], ClineAdapter.FEED_URL)
        self.assertNotIn("recommended", captured["url"])
        self.assertEqual(ids, ["qwen/qwen3:free"])

    def test_airforce_pacing_and_cap(self):
        spec = ProviderSpec(
            provider_id="airforce", name="Api.Airforce",
            base_url="https://api.airforce/v1", claim_url="https://api.airforce",
            key_env="AIRFORCE_API_KEY", max_new_probes_per_run=2,
            probe_pacing_secs=61, reverify_interval_secs=172800,
        )
        self.assertEqual(spec.max_new_probes_per_run, 2)
        self.assertEqual(spec.probe_pacing_secs, 61)
        with mock.patch.dict(os.environ, {"AIRFORCE_API_KEY": "k"}):
            adapter = AirforceAdapter()
        # Pacing: a second probe right after the first waits ~61s.
        sleeps = []
        with mock.patch("time.sleep", side_effect=lambda s: sleeps.append(s)), \
             mock.patch.object(adapter, "post_chat",
                               return_value=(200, {
                                   "model": "m", "choices": [{"message": {"content": "pong"}}],
                                   "usage": {"prompt_tokens": 2},
                               }, 10, {})), \
             mock.patch.object(adapter, "_probe_tools", return_value=None):
            adapter.probe("m1")
            adapter.probe("m2")
        self.assertTrue(any(s >= 60 for s in sleeps))

    def test_nararouter_free_suffix_marker(self):
        # Live-verified 2026-12-17: /v1/models returns the whole
        # catalog; only -free ids can be free (paid ids answer 402).
        payload = {"data": [
            {"id": "glm-5.3-flash-free"},
            {"id": "mistral-medium-free"},
            {"id": "claude-haiku-5.5"},
            {"id": "deepseek-v4.1-flash"},
        ]}
        with mock.patch.dict(os.environ, {"NARAROUTER_API_KEY": "k"}):
            adapter = NaraRouterAdapter()
        with mock.patch.object(adapter, "get_json", return_value=(200, payload)):
            ids = [m["id"] for m in adapter.discover()]
        self.assertEqual(ids, ["glm-5.3-flash-free", "mistral-medium-free"])
        entry = multi._model_entry(adapter.spec, {"id": ids[0], "context_length": 0,
                                                  "supports_tools": None}, NOW)
        self.assertEqual(entry["billing"]["requires_card"], False)
        self.assertEqual(entry["limits"]["rpm"], 30)  # Tier 0 docs 2026-12-18
        self.assertEqual(entry["limits"]["tpd"], 3000000)
        self.assertEqual(entry["limits"]["limit_source"], "docs")

    def test_atria_fixed_entry_keyless_and_keyed(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ATRIA_API_KEY", None)
            adapter = AtriaAdapter()
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        models = adapter.discover()
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0]["id"], "Atria-Dawn")
        self.assertEqual(models[0]["context_length"], 524288)
        with mock.patch.dict(os.environ, {"ATRIA_API_KEY": "k"}):
            adapter = AtriaAdapter()
        self.assertEqual(adapter.spec.probe_mode, "live")
        self.assertEqual(adapter.spec.base_url, "https://api.atria-asi.ai/v1")

    def test_agnes_flash_fallback_and_zero_price(self):
        payload = {"data": [
            {"id": "agnes-3.0-flash"},                       # no price fields -> flash set
            {"id": "agnes-3.0-pro", "price": 0},             # priced zero
            {"id": "agnes-2.5-pro", "price": 5},             # priced non-zero
        ]}
        with mock.patch.dict(os.environ, {"AGNES_API_KEY": "k"}):
            adapter = AgnesAdapter()
        with mock.patch.object(adapter, "get_json", return_value=(200, payload)):
            ids = [m["id"] for m in adapter.discover()]
        self.assertEqual(ids, ["agnes-3.0-flash", "agnes-3.0-pro"])

    def test_siliconflow_zero_price(self):
        payload = {"data": [
            {"id": "qwen/qwen3-8b", "price": 0},
            {"id": "qwen/qwen3-32b", "price": 0.5},
        ]}
        with mock.patch.dict(os.environ, {"SILICONFLOW_API_KEY": "k"}):
            adapter = SiliconFlowAdapter()
        with mock.patch.object(adapter, "get_json", return_value=(200, payload)):
            self.assertEqual([m["id"] for m in adapter.discover()], ["qwen/qwen3-8b"])


class TestBaiPromoWatch(unittest.TestCase):
    def test_400_quota_is_not_free_not_auth(self):
        with mock.patch.dict(os.environ, {"BAI_API_KEY": "k"}):
            adapter = BaiPromoWatchAdapter()
        with mock.patch.object(
            adapter, "post_chat",
            return_value=(400, {"message": "insufficient_user_quota"}, 5, {}),
        ):
            result = adapter.probe("hy3")
        self.assertEqual(result["outcome"], "not_free")

    def test_200_is_ok(self):
        with mock.patch.dict(os.environ, {"BAI_API_KEY": "k"}):
            adapter = BaiPromoWatchAdapter()
        with mock.patch.object(
            adapter, "post_chat",
            return_value=(200, {
                "model": "hy3", "choices": [{"message": {"content": "pong"}}],
                "usage": {"prompt_tokens": 2},
            }, 5, {}),
        ):
            result = adapter.probe("hy3")
        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["echoed_model"], "hy3")

    def test_promo_watch_publishes_200_and_skips_quota_silently(self):
        with mock.patch.dict(os.environ, {"BAI_API_KEY": "k"}):
            adapter = BaiPromoWatchAdapter()

        def fake_probe(model_id):
            if model_id == "hy3":
                return {"outcome": "ok", "supports_tools": None,
                        "measured_limits": {}, "quota": False,
                        "latency_ms": 5, "echoed_model": "hy3",
                        "prompt_tokens": 2}
            return {"outcome": "not_free", "supports_tools": None,
                    "measured_limits": {}, "quota": False,
                    "latency_ms": 5, "echoed_model": None,
                    "prompt_tokens": None}

        entry = {"provider_id": "bai", "models": []}
        pstate = {"pending": [], "strikes": {}, "snapshot_taken": False,
                  "baseline_done": False, "last_canary_at": 0,
                  "last_promo_at": 0, "promo_cursor": 0}
        discovered = [{"id": m, "context_length": 0, "supports_tools": None}
                      for m in ["a-model", "hy3", "z-model"]]
        with mock.patch.object(adapter, "probe", side_effect=fake_probe):
            multi._run_promo_watch(adapter, entry, pstate, discovered, NOW,
                                   None, {"remaining": 3})
        self.assertEqual([m["id"] for m in entry["models"]], ["hy3"])
        self.assertEqual(pstate["strikes"], {})
        self.assertEqual(entry["verification_status"], "live_probed")


if __name__ == "__main__":
    unittest.main()
