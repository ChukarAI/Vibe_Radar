"""Probe failure diagnostics + strike-episode spacing (2026-12-19).

OrcaRouter's two -free models expired as bare "transient" with no HTTP
status anywhere in the sweep log, and three manual dispatches inside
~15 minutes supplied all three strikes. Both halves are pinned here:
the log line carries a redacted reason, and strikes need time between
episodes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi  # noqa: E402
from src.adapters.openai_compat import probe_failure_detail  # noqa: E402


class TestProbeFailureDetail(unittest.TestCase):
    def test_status_code_type_message(self):
        detail = probe_failure_detail(429, {"error": {
            "code": "rate_limit_exceeded", "type": "rate_limit",
            "message": "Too many requests, slow down"}})
        self.assertIn("status=429", detail)
        self.assertIn("code=rate_limit_exceeded", detail)
        self.assertIn("Too many requests", detail)

    def test_token_like_substrings_redacted(self):
        secret = "sk-" + "a" * 40
        detail = probe_failure_detail(401, {"error": {
            "message": f"Invalid API key {secret} provided"}})
        self.assertNotIn(secret, detail)
        self.assertNotIn("a" * 24, detail)
        self.assertIn("<redacted>", detail)

    def test_cloudflare_errors_shape(self):
        detail = probe_failure_detail(400, {"errors": [
            {"code": 8007, "message": "No such model"}]})
        self.assertIn("status=400", detail)
        self.assertIn("code=8007", detail)
        self.assertIn("No such model", detail)

    def test_no_payload_is_status_only(self):
        self.assertEqual(probe_failure_detail(None, None), "status=None")
        self.assertEqual(probe_failure_detail(503, "oops"), "status=503")


class TestStrikeSpacing(unittest.TestCase):
    def test_burst_counts_once(self):
        pstate = {"strikes": {}}
        now = 1_800_000_000
        self.assertEqual(multi._strike(pstate, "m", now), 1)
        self.assertEqual(multi._strike(pstate, "m", now + 60), 1)
        self.assertEqual(multi._strike(pstate, "m", now + 900), 1)

    def test_spaced_failures_accumulate(self):
        pstate = {"strikes": {}}
        now = 1_800_000_000
        self.assertEqual(multi._strike(pstate, "m", now), 1)
        self.assertEqual(multi._strike(pstate, "m", now + 3600), 2)
        self.assertEqual(multi._strike(pstate, "m", now + 7200), 3)

    def test_models_are_independent(self):
        pstate = {"strikes": {}}
        now = 1_800_000_000
        multi._strike(pstate, "a", now)
        self.assertEqual(multi._strike(pstate, "b", now + 60), 1)


class TestAccountGate(unittest.TestCase):
    def test_orca_gate_detail_detected(self):
        detail = probe_failure_detail(429, {"error": {
            "code": "free_rate_limited", "type": "rate_limit_error",
            "message": "Free models are not available to this account "
                       "yet. They require the workspace owner to link "
                       "a GitHub account that has been registered"}})
        self.assertTrue(multi._account_gated({"detail": detail}))

    def test_plain_rate_limit_is_not_a_gate(self):
        detail = probe_failure_detail(429, {"error": {
            "code": "rate_limit_exceeded",
            "message": "Too many requests"}})
        self.assertFalse(multi._account_gated({"detail": detail}))
        self.assertFalse(multi._account_gated({"detail": None}))
        self.assertFalse(multi._account_gated({}))


if __name__ == "__main__":
    unittest.main()
