"""Wave 4 screenshot checks (2026-12-21): byNara Mistral 5 Nano marker
widening, Empero adapter, AI/ML API fixed promo entry.

Live evidence behind these fixtures: byNara public /v1/models (40 rows,
mistral-5-0-nano the only both-prices-zero row; chat probe with the
existing key answered 402 payment_required until redeem), Empero public
/v1/models (8 rows, 3 zero-priced chat + 1 zero-priced speech), AI/ML
API model page stating $0/1M for the uncensored Muse Glimmer build.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.adapters.openai_compat import payload_outcome  # noqa: E402
from src.adapters.registry import build_adapters  # noqa: E402
from src.adapters.wave2 import NaraRouterAdapter  # noqa: E402
from src.adapters.wave4 import AimlApiAdapter, EmperoAdapter  # noqa: E402
from src.model_identity import canonical_model_id  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _without_env(name):
    env = {k: v for k, v in os.environ.items() if k != name}
    return mock.patch.dict(os.environ, env, clear=True)


class TestNaraRouterMarker(unittest.TestCase):
    def test_free_suffix_still_free_even_with_prices(self):
        # glm-5.3-flash-free carries non-zero IDR prices upstream; the
        # suffix arm must keep it.
        self.assertTrue(NaraRouterAdapter._is_free(
            {"id": "glm-5.3-flash-free", "input_idr_per_1m": 192.822,
             "output_idr_per_1m": 624.377}))

    def test_both_prices_zero_is_free(self):
        self.assertTrue(NaraRouterAdapter._is_free(
            {"id": "mistral-5-0-nano", "input_idr_per_1m": 0,
             "output_idr_per_1m": 0}))

    def test_output_zero_only_is_not_free(self):
        # Live rows d1.3-ultra / drex-max-v1.1 / jev-1.14.0 price output
        # 0 with paid input; both fields must be zero.
        self.assertFalse(NaraRouterAdapter._is_free(
            {"id": "d1.3-ultra", "input_idr_per_1m": 300,
             "output_idr_per_1m": 0}))

    def test_missing_prices_are_not_free(self):
        self.assertFalse(NaraRouterAdapter._is_free({"id": "mistral-5-0-nano"}))
        self.assertFalse(NaraRouterAdapter._is_free(
            {"id": "mistral-5-0-nano", "input_idr_per_1m": 0}))

    def test_price_return_self_expires(self):
        self.assertFalse(NaraRouterAdapter._is_free(
            {"id": "mistral-5-0-nano", "input_idr_per_1m": 10,
             "output_idr_per_1m": 10}))

    def test_promo_limits_ride_model_limits(self):
        from src import multi
        with mock.patch.dict(os.environ, {"NARAROUTER_API_KEY": "test-key"}):
            adapter = NaraRouterAdapter()
        entry = multi._model_entry(
            adapter.spec, {"id": "mistral-5-0-nano",
                           "context_length": 1000000,
                           "supports_tools": None,
                           "supports_vision": True}, 0)
        self.assertEqual(entry["limits"]["grant_tokens_total"], 150000000)
        self.assertIn("20B shared pool", entry["limits"]["limit_note"])
        self.assertIsNone(entry["limits"]["rpm"])
        # Stated refresh every sweep must not clobber promo limits back
        # to the provider plan, and plan models keep plan limits.
        plan = multi._model_entry(
            adapter.spec, {"id": "glm-5.3-flash-free",
                           "context_length": 256000,
                           "supports_tools": None,
                           "supports_vision": True}, 0)
        holder = {"models": [entry, plan]}
        multi._refresh_stated_model_fields(holder, adapter.spec)
        self.assertEqual(entry["limits"]["grant_tokens_total"], 150000000)
        self.assertEqual(plan["limits"]["rpm"], 30)
        self.assertIsNone(plan["limits"]["grant_tokens_total"])

    def test_redeem_gate_is_dead_per_model_not_auth(self):
        # Live probe 2026-12-21: 402 payment_required before redeem.
        # Dead per-model keeps it unpublished with no provider hold.
        self.assertEqual(payload_outcome(402, {"error": {
            "code": "payment_required",
            "message": "Insufficient credits. Please top up your balance.",
        }}), "dead")


class TestEmperoAdapter(unittest.TestCase):
    def test_marker_chat_and_both_zero(self):
        free = {"id": "empero/NemoChonk-Nano-95B-A7B-Preview", "kind": "chat",
                "pricing_per_million": {"prompt": "0", "completion": "0"}}
        self.assertTrue(EmperoAdapter._is_free(free))
        self.assertTrue(EmperoAdapter._is_free(
            {"id": "empero/otter-alpha", "kind": "chat",
             "pricing_per_million": {"prompt": 0, "completion": 0}}))

    def test_marker_rejects_speech_and_paid_and_unpriced(self):
        self.assertFalse(EmperoAdapter._is_free(
            {"id": "empero/pivo-v1", "kind": "speech",
             "pricing_per_million": {"prompt": "0", "completion": "0"}}))
        self.assertFalse(EmperoAdapter._is_free(
            {"id": "empero/kojo", "kind": "chat",
             "pricing_per_million": {"prompt": "0.2", "completion": "1.25"}}))
        self.assertFalse(EmperoAdapter._is_free(
            {"id": "empero/x", "kind": "chat"}))
        self.assertFalse(EmperoAdapter._is_free(
            {"id": "empero/x", "kind": "chat",
             "pricing_per_million": {"prompt": "0"}}))

    def test_spec_keyless_catalog_sync_keyed_live(self):
        with _without_env("EMPERO_API_KEY"):
            adapter = EmperoAdapter()
        self.assertTrue(adapter.spec.requires_key)
        self.assertTrue(adapter.configured())
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        with mock.patch.dict(os.environ, {"EMPERO_API_KEY": "test-key"}):
            adapter = EmperoAdapter()
        self.assertEqual(adapter.spec.probe_mode, "live")
        self.assertEqual(adapter.spec.provider_id, "empero")
        self.assertEqual(adapter.spec.base_url, "https://api.empero.org/v1")
        self.assertEqual(adapter.spec.access_section, "truly_free")
        self.assertEqual(adapter.spec.trust_tier, "B")
        self.assertEqual(adapter.spec.default_limits["rpm"], 600)
        self.assertEqual(adapter.spec.default_limits["limit_source"], "docs")


class TestAimlApiAdapter(unittest.TestCase):
    def test_fixed_promo_entry_catalog_only(self):
        with mock.patch.dict(os.environ, {"AIMLAPI_API_KEY": "test-key"}):
            adapter = AimlApiAdapter()
        # Catalog-only even keyed: no pricing in /models, $0 is stated
        # on the model page only; a later wave flips to probing.
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        self.assertEqual(adapter.spec.provider_id, "aimlapi")
        self.assertEqual(adapter.spec.base_url, "https://api.aimlapi.com/v1")
        self.assertEqual(adapter.spec.access_section, "truly_free")
        self.assertTrue(adapter.spec.requires_key)
        self.assertEqual(adapter.spec.trust_tier, "B")
        ids = [m["id"] for m in adapter.FIXED]
        self.assertEqual(ids, ["aimlapi/muse-glimmer-1.5-30b-uncensored"])
        self.assertEqual(adapter.FIXED[0]["context_length"], 262144)
        # The priced Qwen4 uncensored row must never sneak in.
        self.assertFalse(any("qwen" in i.lower() for i in ids))

    def test_canonical_keeps_uncensored_suffix(self):
        self.assertNotEqual(
            canonical_model_id("aimlapi/muse-glimmer-1.5-30b-uncensored"),
            canonical_model_id("empero/Muse-Glimmer-1.5-30B"))


class TestWave4Wiring(unittest.TestCase):
    def test_registry_and_allowlist_and_workflow(self):
        ids = [a.spec.provider_id for a in build_adapters()]
        self.assertEqual(ids.count("empero"), 1)
        self.assertEqual(ids.count("aimlapi"), 1)
        self.assertIn("empero.org", config.DOMAIN_ALLOWLIST)
        self.assertIn("aimlapi.com", config.DOMAIN_ALLOWLIST)
        workflow = (ROOT / ".github" / "workflows" / "radar.yml").read_text()
        self.assertIn("EMPERO_API_KEY: ${{ secrets.EMPERO_API_KEY }}", workflow)
        self.assertIn("AIMLAPI_API_KEY: ${{ secrets.AIMLAPI_API_KEY }}", workflow)


if __name__ == "__main__":
    unittest.main()
