"""Strike-grace last_verified honesty (2026-12-23 live audit).

Pollinations openai-fast published with a fresh last_verified while
its only chat probe was transient and probe_ok was 0: the model
stays published inside its strike grace, and the verifier stamped
last_verified whenever models was non-empty. last_verified now
requires an ok probe this sweep; publish repair + audit reject the
persisted shape (model and keyless-endpoint level).
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import publishers, verifier  # noqa: E402

NOW = 1798008706


def _endpoint(**kw):
    ep = {
        "name": "Pollinations Text",
        "base_url": "https://text.pollinations.ai/openai",
        "check_url": "https://text.pollinations.ai/models",
        "models": ["openai-fast"],
    }
    ep.update(kw)
    return ep


def _run(post_status):
    catalog = {"provider_models": [], "keyless_endpoints": [_endpoint()]}
    state = {"strikes": {}}
    get_resp = mock.Mock(status_code=200)
    get_resp.json.return_value = [
        {"name": "openai-fast", "tier": "anonymous"}]
    post_resp = mock.Mock(status_code=post_status)
    post_resp.text = "upstream error"
    with mock.patch.object(verifier.requests, "get",
                           return_value=get_resp), \
            mock.patch.object(verifier.requests, "post",
                              return_value=post_resp):
        catalog, _ = verifier.reverify_catalog(catalog, state, None)
    return catalog["keyless_endpoints"][0]


class GraceLastVerified(unittest.TestCase):
    def test_transient_grace_keeps_model_without_fresh_verified(self):
        endpoint = _run(503)
        self.assertEqual(endpoint["models"], ["openai-fast"])
        self.assertNotIn("last_verified", endpoint)

    def test_ok_probe_stamps_verified(self):
        endpoint = _run(200)
        self.assertEqual(endpoint["models"], ["openai-fast"])
        self.assertIsInstance(endpoint["last_verified"], int)

    def test_repair_drops_verified_stamped_by_failed_probe(self):
        repaired = publishers._repair_probe_claims({
            "identity": "unknown", "identity_checked_at": None,
            "last_verified": NOW, "last_probe_at": NOW,
            "last_probe_outcome": "transient",
            "probe_ok": 0, "probe_total": 0})
        self.assertIsNone(repaired["last_verified"])

    def test_repair_keeps_verified_with_earlier_ok(self):
        repaired = publishers._repair_probe_claims({
            "identity": "unknown", "identity_checked_at": None,
            "last_verified": NOW, "last_probe_at": NOW,
            "last_probe_outcome": "transient",
            "probe_ok": 1, "probe_total": 4})
        self.assertEqual(repaired["last_verified"], NOW)

    def test_keyless_health_drops_grace_verified(self):
        health = publishers._keyless_endpoint_health(
            {"name": "Pollinations Text", "last_verified": NOW,
             "model_health": {"openai-fast": {
                 "last_probe_at": NOW,
                 "last_probe_outcome": "transient"}}},
            [{"id": "openai-fast"}], None)
        self.assertEqual(health["status"], "live")
        self.assertIsNone(health["last_verified"])
        self.assertIsNone(health["last_probe_ok_at"])


if __name__ == "__main__":
    unittest.main()
