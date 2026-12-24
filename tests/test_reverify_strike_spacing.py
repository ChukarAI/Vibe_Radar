"""OpenRouter reverify strike governance (2026-12-24 diagnosis).

particle-1 and gemma-4-31b expired from provider_models while still
listed on OpenRouter: upstream 429 saturation burned 3 transient
strikes, two of them 10 minutes apart. The multi-provider runner
already requires >=1h between strike episodes; reverify now does
too, and account-quota 429s rotate keys instead of striking.
"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import verifier  # noqa: E402


def _catalog():
    return {
        "provider_models": [{
            "id": "particle-ai/particle-1:free",
            "last_verified": int(time.time()) - 90000,
            "probe_ok": 1, "probe_total": 1,
        }],
        "keyless_endpoints": [],
    }


def _probe(outcome, quota=False):
    return {"outcome": outcome, "supports_tools": None,
            "measured_limits": {}, "quota": quota, "latency_ms": 10}


class TestStrikeSpacing(unittest.TestCase):
    def test_burst_within_hour_is_one_strike(self):
        state = {"strikes": {}}
        with mock.patch.object(verifier, "probe_model",
                               return_value=_probe("transient")):
            catalog, expired = verifier.reverify_catalog(
                _catalog(), state, "key1")
            self.assertEqual(expired, [])
            self.assertEqual(state["strikes"]["particle-ai/particle-1:free"], 1)
            catalog, expired = verifier.reverify_catalog(
                catalog, state, "key1")
        self.assertEqual(expired, [])
        self.assertEqual(len(catalog["provider_models"]), 1)
        self.assertEqual(state["strikes"]["particle-ai/particle-1:free"], 1)
        # Probe evidence still counts even when the strike does not.
        self.assertEqual(catalog["provider_models"][0]["probe_total"], 3)

    def test_spaced_strikes_still_expire(self):
        state = {"strikes": {"particle-ai/particle-1:free": 2},
                 "strike_at": {"particle-ai/particle-1:free":
                               int(time.time()) - 7200}}
        with mock.patch.object(verifier, "probe_model",
                               return_value=_probe("transient")):
            catalog, expired = verifier.reverify_catalog(
                _catalog(), state, "key1")
        self.assertEqual(len(expired), 1)
        self.assertEqual(expired[0]["reason"], "repeated_failures")
        self.assertEqual(catalog["provider_models"], [])
        self.assertNotIn("particle-ai/particle-1:free", state["strikes"])
        self.assertNotIn("particle-ai/particle-1:free", state["strike_at"])

    def test_quota_rotates_key_without_strike(self):
        state = {"strikes": {}}
        probes = [_probe("transient", quota=True), _probe("ok")]
        with mock.patch.object(verifier, "probe_model", side_effect=probes):
            catalog, expired = verifier.reverify_catalog(
                _catalog(), state, "key1,key2")
        self.assertEqual(expired, [])
        self.assertEqual(state["strikes"], {})
        self.assertEqual(
            catalog["provider_models"][0]["last_probe_outcome"], "ok")

    def test_all_keys_quota_keeps_entry_no_strike(self):
        state = {"strikes": {}}
        with mock.patch.object(
                verifier, "probe_model",
                return_value=_probe("transient", quota=True)):
            catalog, expired = verifier.reverify_catalog(
                _catalog(), state, "key1,key2")
        self.assertEqual(expired, [])
        self.assertEqual(len(catalog["provider_models"]), 1)
        self.assertEqual(state["strikes"], {})


if __name__ == "__main__":
    unittest.main()
