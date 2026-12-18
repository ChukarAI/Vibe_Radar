"""OrcaRouter live adapter (promoted from catalog-only offer 2026-12-17).

Free marker per docs.orcarouter.ai/routing/free-models: pricing block
with a single zero per-request entry and no per-token prices.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.adapters.registry import build_adapters  # noqa: E402
from src.adapters.wave2 import OrcaRouterAdapter, _orca_free_marker  # noqa: E402


class TestOrcaFreeMarker(unittest.TestCase):
    def test_zero_request_price_is_free(self):
        self.assertTrue(_orca_free_marker(
            {"id": "deepseek/deepseek-v4.1-flash-1214-free",
             "pricing": {"request": "0.000000"}}))

    def test_paid_per_request_is_not_free(self):
        # Image/video models are per-request priced but paid.
        self.assertFalse(_orca_free_marker(
            {"id": "google/imagen-4.0-generate-001",
             "pricing": {"request": "0.040000"}}))

    def test_per_token_pricing_is_not_free(self):
        self.assertFalse(_orca_free_marker(
            {"id": "amazon/ergo-1.0",
             "pricing": {"prompt": "0.0000010000",
                         "completion": "0.0000030000"}}))

    def test_missing_pricing_is_not_free(self):
        self.assertFalse(_orca_free_marker({"id": "orcarouter/free"}))
        self.assertFalse(_orca_free_marker({"id": "x", "pricing": None}))


class TestOrcaSpec(unittest.TestCase):
    def test_spec_is_live_truly_free(self):
        # Keyed: live probing. Keyless: catalog sync of the public
        # /models list (verified 2026-12-18), never a stale carry.
        with mock.patch.dict(os.environ, {"ORCAROUTER_API_KEY": "test-key"}):
            spec = OrcaRouterAdapter().spec
        self.assertEqual(spec.provider_id, "orcarouter")
        self.assertEqual(spec.access_section, "truly_free")
        self.assertEqual(spec.probe_mode, "live")
        self.assertEqual(spec.key_env, "ORCAROUTER_API_KEY")
        self.assertFalse(spec.default_billing["requires_card"])
        self.assertFalse(spec.default_billing["requires_deposit"])
        self.assertEqual(spec.default_limits["rpm"], 10)
        self.assertEqual(spec.default_limits["rpd"], 50)

    def test_registry_has_one_orcarouter(self):
        ids = [a.spec.provider_id for a in build_adapters()]
        self.assertEqual(ids.count("orcarouter"), 1)


if __name__ == "__main__":
    unittest.main()
