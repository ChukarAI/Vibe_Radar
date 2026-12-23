"""Keyless probe evidence (2026-12-23 live audit).

Pollinations openai-fast published last_probe_outcome=ok with probe
counters 0/0, success_rate and latency null: the keyless chat probe
recorded outcome only, so the one live keyless route could never be
ranked by reliability. Counters/latency now accumulate in
model_health, multi carries them into the provider entry, publish
seeds the honest minimum 1/1 beside a legacy ok stamp, and the
audit rejects ok-with-0/0.
"""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi, publishers, verifier  # noqa: E402

NOW = 1798017675


def _run(post_status, endpoint=None):
    ep = endpoint or {
        "name": "Pollinations Text",
        "base_url": "https://text.pollinations.ai/openai",
        "check_url": "https://text.pollinations.ai/models",
        "models": ["openai-fast"],
    }
    catalog = {"provider_models": [], "keyless_endpoints": [ep]}
    get_resp = mock.Mock(status_code=200)
    get_resp.json.return_value = [
        {"name": "openai-fast", "tier": "anonymous",
         "tools": True, "vision": False}]
    post_resp = mock.Mock(status_code=post_status)
    post_resp.text = "upstream error"
    with mock.patch.object(verifier.requests, "get",
                           return_value=get_resp), \
            mock.patch.object(verifier.requests, "post",
                              return_value=post_resp):
        catalog, _ = verifier.reverify_catalog(
            catalog, {"strikes": {}}, None)
    return catalog["keyless_endpoints"][0]


class KeylessProbeEvidence(unittest.TestCase):
    def test_ok_probe_records_counters_and_latency(self):
        health = _run(200)["model_health"]["openai-fast"]
        self.assertEqual(health["probe_ok"], 1)
        self.assertEqual(health["probe_total"], 1)
        self.assertIsInstance(health["latency_ms"], int)
        self.assertEqual(health["latency_samples"], [health["latency_ms"]])
        self.assertEqual(health["last_ok_at"], health["last_probe_at"])

    def test_counters_accumulate_across_sweeps(self):
        endpoint = _run(200)
        health = _run(503, endpoint)["model_health"]["openai-fast"]
        self.assertEqual(health["probe_ok"], 1)
        self.assertEqual(health["probe_total"], 2)
        self.assertEqual(health["last_probe_outcome"], "transient")
        self.assertLessEqual(health["last_ok_at"], health["last_probe_at"])
        self.assertEqual(len(health["latency_samples"]), 1)

    def test_429_counts_ok_without_latency_sample(self):
        health = _run(429)["model_health"]["openai-fast"]
        self.assertEqual((health["probe_ok"], health["probe_total"]), (1, 1))
        self.assertEqual(health["latency_samples"], [])
        self.assertNotIn("latency_ms", health)

    def test_multi_carries_evidence_into_provider_entry(self):
        endpoint = _run(200)
        entries = multi._keyless_provider_entries(
            {"keyless_endpoints": [endpoint]}, NOW)
        model = entries[0]["models"][0]
        self.assertEqual((model["probe_ok"], model["probe_total"]), (1, 1))
        self.assertEqual(model["latency_samples"],
                         [model["latency_ms"]])
        self.assertEqual(model["last_verified"], model["last_probe_at"])

    def test_publish_seeds_minimum_beside_legacy_ok_stamp(self):
        legacy = {"last_probe_outcome": "ok",
                  "probe_ok": 0, "probe_total": 0}
        self.assertEqual(publishers._probe_counters(legacy), (1, 1))
        self.assertEqual(
            publishers._probe_stats(legacy)["success_rate"], 1.0)
        recorded = {"last_probe_outcome": "ok",
                    "probe_ok": 3, "probe_total": 5}
        self.assertEqual(publishers._probe_counters(recorded), (3, 5))
        never = {"last_probe_outcome": None,
                 "probe_ok": 0, "probe_total": 0}
        self.assertEqual(publishers._probe_counters(never), (0, 0))

    def test_audit_rejects_ok_stamp_with_zero_counters(self):
        catalog_path = (Path(__file__).resolve().parent.parent
                        / "docs" / "catalog.json")
        catalog = json.loads(catalog_path.read_text())
        broken = copy.deepcopy(catalog)
        for provider in broken["providers_catalog"]:
            if provider["provider_id"] == "pollinations":
                provider["models"][0]["probe_ok"] = 0
                provider["models"][0]["probe_total"] = 0
                provider["models"][0]["last_probe_outcome"] = "ok"
        problems = publishers.audit_catalog(broken)
        self.assertTrue(
            any("ok probe stamp with counters 0/0" in p
                for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
