"""Keyless model completeness (2026-12-20 audit).

Live bug: keyless_endpoints models carried identity/health/latency
but no billing/limits/tiers/category/added_at/latency_samples at
all, while providers_catalog entries for the same routes had them.
Kilo's documented anonymous rph=200 cap was therefore invisible in
the section Router reads for keyless routes, despite the README
contract promising billing/limits/tiers on model entries in every
section. Keyless copies now enrich those fields from their own
provider's entry (normalized exactly as providers_catalog), an
unresolved endpoint gets honest empty defaults, and audit_catalog
rejects a keyless copy whose fields disagree with its own entry.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers  # noqa: E402


def _catalog():
    return {
        "provider_models": [],
        "keyless_endpoints": [{
            "name": "Kilo Gateway", "provider_id": "kilo",
            "base_url": "https://api.kilo.ai/api/gateway",
            "check_url": "https://api.kilo.ai/api/gateway/models",
            "models": ["kilo-auto/free"],
        }, {
            "name": "Mystery", "base_url": "https://example.invalid/v1",
            "models": ["unknown/model"],
        }],
        "providers_catalog": [{
            "provider_id": "kilo", "name": "Kilo Gateway",
            "base_url": "https://api.kilo.ai/api/gateway",
            "verification_status": "live_probed",
            "last_discovery_at": 3,
            "models": [{
                "id": "kilo-auto/free", "context_length": 256000,
                "supports_tools": True, "supports_vision": False,
                "identity": "suspect", "identity_checked_at": 200,
                "latency_ms": 817, "latency_measured_at": 200,
                "latency_samples": [700, 817, 900],
                "last_verified": 200, "probe_ok": 3, "probe_total": 3,
                "last_probe_at": 200, "last_probe_outcome": "ok",
                "added_at": 100,
                "billing": {"offer_type": "free_tier",
                            "requires_card": False,
                            "requires_deposit": False},
                "limits": {"rph": 200, "limit_source": "docs",
                           "limit_note": "anonymous per-IP"},
            }],
        }],
    }


class TestKeylessCompleteness(unittest.TestCase):
    def _write(self, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(catalog, {})
            return json.loads((docs / "catalog.json").read_text())

    def test_keyless_carries_own_provider_billing_and_limits(self):
        out = self._write(_catalog())
        model = out["keyless_endpoints"][0]["models"][0]
        entry = out["providers_catalog"][0]["models"][0]
        for field in ("category", "billing", "tiers", "limits",
                      "added_at", "latency_measured_at",
                      "latency_samples"):
            self.assertEqual(model[field], entry[field], field)
        self.assertEqual(model["limits"]["rph"], 200)
        self.assertEqual(model["added_at"], 100)
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_unresolved_endpoint_gets_honest_empty_defaults(self):
        out = self._write(_catalog())
        model = out["keyless_endpoints"][1]["models"][0]
        self.assertIsNone(model["limits"]["rph"])
        self.assertIsNone(model["added_at"])
        self.assertEqual(model["latency_samples"], [])
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_audit_rejects_keyless_limits_disagreeing_with_entry(self):
        out = self._write(_catalog())
        out["keyless_endpoints"][0]["models"][0]["limits"]["rph"] = 999
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("keyless/Kilo Gateway" in p
                            and "limits" in p for p in problems),
                        problems)

    def test_audit_rejects_keyless_missing_billing(self):
        out = self._write(_catalog())
        del out["keyless_endpoints"][0]["models"][0]["billing"]
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("keyless/Kilo Gateway" in p
                            and "billing" in p for p in problems),
                        problems)


if __name__ == "__main__":
    unittest.main()
