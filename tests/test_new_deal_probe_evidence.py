"""New-deal probe evidence (2026-12-21 audit).

Live bug: google/gemma-4-31b-it:free entered provider_models with
last_probe_outcome=ok but probe_ok/probe_total 0/0, latency null,
and no latency_samples/latency_measured_at keys at all (8/9
provider_models carried them). verify_new_deals discarded the
admitting probe's latency and _entry_from_deal stamped ok without
counters, so a brand-new model published success_rate/latency null
until its first reverify up to 24h later. The router-feed card
likewise dropped probe counters and the raw latency window.

Fix: the admitting ok probe seeds counters 1/1 + latency window,
write_catalog normalizes field presence for persisted entries,
audit_catalog hard-rejects absent counters/latency fields, and
the router-feed card carries the same evidence.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers, verifier  # noqa: E402


def _deal():
    return {
        "openrouter_id": "google/gemma-4-31b-it:free",
        "provider": "google", "model_id": "gemma-4-31b-it",
        "deal_type": "free_tier", "routable": True,
        "context_length": 262144, "supports_tools": True,
        "supports_vision": True,
        "claim_url": "https://openrouter.ai/google/gemma-4-31b-it:free",
        "summary": "Google: Gemma 4 31B (free) is now free on "
                   "OpenRouter (262,144 ctx, tools: yes).",
    }


class TestNewDealProbeEvidence(unittest.TestCase):
    def test_admitting_probe_seeds_counters_and_latency(self):
        probe = {"outcome": "ok", "supports_tools": True,
                 "measured_limits": {}, "quota": False,
                 "latency_ms": 432}
        with mock.patch.object(verifier, "probe_model",
                               return_value=probe):
            verified, retryable = verifier.verify_new_deals(
                [_deal()], "k")
        self.assertEqual(retryable, [])
        entry = verifier.deals_to_catalog_entries(verified)[0]
        self.assertEqual(entry["probe_ok"], 1)
        self.assertEqual(entry["probe_total"], 1)
        self.assertEqual(entry["latency_ms"], 432)
        self.assertEqual(entry["latency_samples"], [432])
        self.assertEqual(entry["latency_measured_at"],
                         entry["last_verified"])
        self.assertEqual(entry["last_probe_outcome"], "ok")

    def test_entry_without_probe_evidence_still_carries_fields(self):
        entry = verifier.deals_to_catalog_entries([_deal()])[0]
        self.assertEqual(entry["probe_ok"], 0)
        self.assertEqual(entry["probe_total"], 0)
        self.assertIsNone(entry["latency_ms"])
        self.assertIsNone(entry["latency_measured_at"])
        self.assertEqual(entry["latency_samples"], [])


def _catalog():
    # Persisted pre-fix shape: no latency_samples/measured_at keys.
    return {
        "provider_models": [{
            "id": "google/gemma-4-31b-it:free", "provider": "google",
            "model_id": "gemma-4-31b-it", "deal_type": "free_tier",
            "context_length": 262144, "supports_tools": True,
            "supports_vision": True,
            "claim_url": "https://openrouter.ai/google/gemma-4-31b-it:free",
            "summary": "Google: Gemma 4 31B (free) is now free on "
                       "OpenRouter (262,144 ctx, tools: yes).",
            "added_at": 100, "last_verified": 200,
            "last_probe_at": 200, "last_probe_outcome": "ok",
            "probe_ok": 0, "probe_total": 0,
        }],
        "keyless_endpoints": [],
        "providers_catalog": [{
            "provider_id": "openrouter", "name": "OpenRouter",
            "base_url": "https://openrouter.ai/api/v1",
            "verification_status": "live_probed",
            "access_section": "truly_free",
            "last_discovery_at": 200,
            "models": [{
                "id": "google/gemma-4-31b-it:free",
                "context_length": 262144, "supports_tools": True,
                "supports_vision": True, "identity": "verified",
                "identity_checked_at": 200, "added_at": 100,
                "last_verified": 200, "latency_ms": None,
                "latency_measured_at": None, "latency_samples": [],
                "probe_ok": 0, "probe_total": 0,
                "last_probe_at": 200, "last_probe_outcome": "ok",
            }],
        }],
    }


class TestPublishPresence(unittest.TestCase):
    def _write(self, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(catalog, {})
            return json.loads((docs / "catalog.json").read_text())

    def test_persisted_entry_gains_latency_fields(self):
        out = self._write(_catalog())
        model = out["provider_models"][0]
        self.assertEqual(model["latency_samples"], [])
        self.assertIsNone(model["latency_measured_at"])
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_audit_rejects_absent_latency_samples(self):
        out = self._write(_catalog())
        del out["provider_models"][0]["latency_samples"]
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("latency_samples" in p for p in problems),
                        problems)

    def test_audit_rejects_absent_probe_counters(self):
        out = self._write(_catalog())
        del out["providers_catalog"][0]["models"][0]["probe_total"]
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("probe counters" in p for p in problems),
                        problems)

    def test_router_card_carries_probe_evidence(self):
        provider = _catalog()["providers_catalog"][0]
        provider["models"][0].update({
            "probe_ok": 3, "probe_total": 4, "latency_ms": 300,
            "latency_measured_at": 200,
            "latency_samples": [250, 300, 350],
            "identity_attempted_at": 190,
        })
        card = publishers._router_provider_card(provider, {})
        model = card["models"][0]
        self.assertEqual(model["probe_ok"], 3)
        self.assertEqual(model["probe_total"], 4)
        self.assertEqual(model["latency_samples"], [250, 300, 350])
        self.assertEqual(model["identity_attempted_at"], 190)


if __name__ == "__main__":
    unittest.main()
