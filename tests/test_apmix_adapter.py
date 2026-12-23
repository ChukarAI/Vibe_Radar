"""APMix re-probe wave tests (2026-12-23).

Live findings behind this: APMix was rejected in the morning owner-key
wave (keyed /models 200 with zero rows, unstated grant, substitution
reports). The provider then activated hy4-flash-free on the owner's
account; the re-probe with the existing key proved /v1/models lists
exactly one plan="free" row (context_window 1024000, multiplier 0.1),
chat ping 200 with exact echo and zero credit, needle retrieved from
a 25,285-token prompt. Docs: 5M free weighted tokens per new account,
no expiry, no card, model counts 0.1x. One-time grant means
credits_only, never truly_free.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.adapters.registry import build_adapters  # noqa: E402
from src.adapters.wave4 import ApmixAdapter  # noqa: E402

LIVE_ROW = {"id": "hy4-flash-free", "object": "model", "created": 0,
            "owned_by": "hunyuan", "display_name": "Hy4 Flash Free",
            "context_window": 1024000, "multiplier": 0.1, "plan": "free"}


def _adapter():
    with mock.patch.dict(os.environ, {"APMIX_API_KEY": "test-key"}):
        return ApmixAdapter()


class TestApmixAdapter(unittest.TestCase):
    def test_spec_is_credits_only_grant(self):
        spec = _adapter().spec
        self.assertEqual(spec.provider_id, "apmix")
        self.assertEqual(spec.access_section, "credits_only")
        self.assertTrue(spec.requires_key)
        self.assertEqual(spec.key_env, "APMIX_API_KEY")
        self.assertEqual(spec.trust_tier, "B")
        self.assertEqual(spec.default_billing["offer_type"], "free_credits")
        self.assertIs(spec.default_billing["requires_card"], False)
        self.assertEqual(spec.default_limits["grant_tokens_total"], 5000000)
        self.assertEqual(spec.default_limits["limit_source"], "docs")

    def test_marker_is_stated_plan_not_suffix(self):
        self.assertTrue(ApmixAdapter._is_free(LIVE_ROW))
        # A -free suffix on a paid plan row must not publish.
        self.assertFalse(ApmixAdapter._is_free(
            {"id": "hy4-flash-free", "plan": "starter"}))
        self.assertFalse(ApmixAdapter._is_free({"id": "hy4-flash"}))
        self.assertFalse(ApmixAdapter._is_free({"id": "x", "plan": None}))

    def test_discover_harvests_stated_context(self):
        adapter = _adapter()
        paid = {"id": "gpt-5.6-luna", "plan": "starter",
                "context_window": 400000}
        with mock.patch.object(adapter, "fetch_models_payload",
                               return_value=[LIVE_ROW, paid]):
            models = adapter.discover()
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0]["id"], "hy4-flash-free")
        self.assertEqual(models[0]["context_length"], 1024000)
        # Row states neither tools nor vision: stays unstated.
        self.assertIsNone(models[0]["supports_tools"])
        self.assertIsNone(models[0]["supports_vision"])

    def test_registered_and_allowlisted(self):
        ids = [a.spec.provider_id for a in build_adapters()]
        self.assertIn("apmix", ids)
        self.assertIn("apmix.ai", config.DOMAIN_ALLOWLIST)
        self.assertEqual(config.TRUST_TIERS["apmix"], "B")


if __name__ == "__main__":
    unittest.main()
