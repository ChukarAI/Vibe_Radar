"""Keyless endpoint tombstone + re-seed (2026-12-19).

Pollinations openai-fast died on a stale upstream alias; kept=[]
counted the endpoint itself down, three strikes expired it, and the
seed guard prevented its return — so the promised auto-recovery when
Pollinations fixes the alias could never happen. A live check_url now
keeps the endpoint as an empty tombstone re-probed every sweep, and a
missing config endpoint re-seeds empty.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import main, verifier  # noqa: E402


def _endpoint():
    return {
        "name": "Pollinations Text",
        "base_url": "https://text.pollinations.ai/openai",
        "check_url": "https://text.pollinations.ai/models",
        "models": ["openai-fast"],
    }


class KeylessTombstone(unittest.TestCase):
    def test_live_check_url_keeps_empty_endpoint(self):
        catalog = {"provider_models": [], "keyless_endpoints": [_endpoint()]}
        state = {"strikes": {}}
        get_resp = mock.Mock(status_code=200)
        get_resp.json.return_value = [
            {"name": "openai-fast", "tier": "anonymous"}]
        post_resp = mock.Mock(status_code=400)
        post_resp.text = "invalid model/alias"
        with mock.patch.object(verifier.requests, "get",
                               return_value=get_resp), \
                mock.patch.object(verifier.requests, "post",
                                  return_value=post_resp):
            for _ in range(5):
                catalog, expired = verifier.reverify_catalog(
                    catalog, state, None)
        self.assertEqual(len(catalog["keyless_endpoints"]), 1)
        endpoint = catalog["keyless_endpoints"][0]
        self.assertEqual(endpoint["models"], [])
        self.assertEqual(
            endpoint["model_health"]["openai-fast"]["last_probe_outcome"],
            "dead")
        self.assertEqual(expired, [])

    def test_recovery_republishes(self):
        catalog = {"provider_models": [], "keyless_endpoints": [_endpoint()]}
        catalog["keyless_endpoints"][0]["models"] = []
        state = {"strikes": {}}
        get_resp = mock.Mock(status_code=200)
        get_resp.json.return_value = [
            {"name": "openai-fast", "tier": "anonymous"}]
        with mock.patch.object(verifier.requests, "get",
                               return_value=get_resp), \
                mock.patch.object(verifier.requests, "post",
                                  return_value=mock.Mock(status_code=200)):
            catalog, _ = verifier.reverify_catalog(catalog, state, None)
        self.assertEqual(catalog["keyless_endpoints"][0]["models"],
                         ["openai-fast"])

    def test_missing_config_endpoint_reseeds_empty(self):
        catalog = {"keyless_endpoints": []}
        state = {"keyless_seeded": ["Pollinations Text"]}
        main._seed_keyless(catalog, state)
        self.assertEqual(len(catalog["keyless_endpoints"]), 1)
        self.assertEqual(catalog["keyless_endpoints"][0]["models"], [])

    def test_present_endpoint_not_duplicated(self):
        catalog = {"keyless_endpoints": [_endpoint()]}
        state = {"keyless_seeded": []}
        main._seed_keyless(catalog, state)
        self.assertEqual(len(catalog["keyless_endpoints"]), 1)
        self.assertEqual(catalog["keyless_endpoints"][0]["models"],
                         ["openai-fast"])


if __name__ == "__main__":
    unittest.main()
