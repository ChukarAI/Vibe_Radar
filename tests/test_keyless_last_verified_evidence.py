"""Keyless endpoint last_verified = last ok probe (2026-12-24).

Live audit: LLM7's keyless endpoint published last_verified 12.0h
after its last ok probe (Kilo +13.2h the sweep before) — the
adapter emit path re-stamped it to sweep time whenever models were
published, although models reverify on a 24h cadence and most
sweeps probe nothing. README contract: "when a model last actually
worked; a reachable model list alone never refreshes it." Same
class as the Pollinations check_url stamp fixed 2026-12-22, still
live on adapter-emitted endpoints. Emit now stamps own ok evidence,
publish repair clamps to the last ok probe, and audit_catalog
hard-rejects last_verified != last_probe_ok_at on live endpoints
too, plus a stamp with no probe evidence at all.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi, publishers  # noqa: E402

NOW = 1798200000
OK_AT = NOW - 12 * 3600


def _spec():
    return SimpleNamespace(
        keyless_name="LLM7", provider_id="llm7", name="LLM7",
        keyless_base_url="https://api.llm7.example/v1",
        keyless_check_url="https://api.llm7.example/v1/models")


def _entry():
    return {"models": [{"id": "gemma4:31b", "last_verified": OK_AT}],
            "last_probe_ok_at": OK_AT}


class TestEmitStampsEvidence(unittest.TestCase):
    def test_existing_endpoint_not_restamped_fresh(self):
        catalog = {"keyless_endpoints": [
            {"name": "LLM7", "models": ["gemma4:31b"],
             "last_verified": NOW}]}
        multi._emit_keyless_endpoint(catalog, _spec(), _entry(), NOW)
        self.assertEqual(
            catalog["keyless_endpoints"][0]["last_verified"], OK_AT)

    def test_new_endpoint_stamps_evidence_not_now(self):
        catalog = {}
        multi._emit_keyless_endpoint(catalog, _spec(), _entry(), NOW)
        endpoint = catalog["keyless_endpoints"][0]
        self.assertEqual(endpoint["last_verified"], OK_AT)
        self.assertEqual(endpoint["added_at"], NOW)

    def test_no_evidence_publishes_null(self):
        catalog = {}
        entry = {"models": [{"id": "x", "last_verified": None}]}
        multi._emit_keyless_endpoint(catalog, _spec(), entry, NOW)
        self.assertIsNone(catalog["keyless_endpoints"][0]["last_verified"])


class TestPublishRepairAndAudit(unittest.TestCase):
    def test_health_clamps_to_last_ok_probe(self):
        endpoint = {"name": "LLM7", "last_verified": NOW,
                    "model_health": {"gemma4:31b": {
                        "last_probe_at": OK_AT,
                        "last_probe_outcome": "ok"}}}
        health = publishers._keyless_endpoint_health(
            endpoint, [{"id": "gemma4:31b"}], None)
        self.assertEqual(health["status"], "live")
        self.assertEqual(health["last_verified"], OK_AT)
        self.assertEqual(health["last_probe_ok_at"], OK_AT)

    def _catalog(self, endpoint):
        return {"provider_models": [], "daily_free_chain": [],
                "providers": [], "providers_catalog": [],
                "infra_catalog": [], "keyless_endpoints": [endpoint]}

    def test_audit_rejects_fresh_stamp_beside_old_ok(self):
        endpoint = {"name": "LLM7", "status": "live", "models": [],
                    "last_probe_at": OK_AT, "last_probe_outcome": "ok",
                    "last_probe_ok_at": OK_AT, "last_verified": NOW}
        problems = publishers.audit_catalog(self._catalog(endpoint))
        self.assertTrue(any("last_verified" in p for p in problems))

    def test_audit_rejects_stamp_without_probe_evidence(self):
        endpoint = {"name": "LLM7", "status": "live", "models": [],
                    "last_probe_at": None, "last_probe_outcome": None,
                    "last_probe_ok_at": None, "last_verified": NOW}
        problems = publishers.audit_catalog(self._catalog(endpoint))
        self.assertTrue(any("no probe evidence" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
