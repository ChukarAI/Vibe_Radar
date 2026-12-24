"""Keyless endpoint status honesty (2026-12-22 audit).

Live bug: the Pollinations tombstone (0 working models, latest chat
probe dead) published with a fresh last_verified — verifier stamped
it whenever the model-list check_url answered — and no status field,
so the portal rendered it exactly like the live Kilo/LLM7 keyless
cards. Endpoints now publish explicit status (live/down), a probe
stamp, and a last_verified that only a working model can refresh;
audit_catalog rejects the old shape and the portal badges DOWN.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers, verifier  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _catalog():
    return {
        "provider_models": [],
        "keyless_endpoints": [{
            "name": "Pollinations Text", "provider_id": "pollinations",
            "base_url": "https://text.pollinations.ai/openai",
            "check_url": "https://text.pollinations.ai/models",
            "models": [], "added_at": 100,
            # Inflated persisted stamp: check_url answered this sweep
            # while the only chat probe was dead.
            "last_verified": 999,
            "model_health": {"openai-fast": {
                "last_probe_at": 900, "last_probe_outcome": "dead",
                "http_status": 400}},
        }, {
            "name": "Kilo Gateway", "provider_id": "kilo",
            "base_url": "https://api.kilo.ai/api/gateway",
            "check_url": "https://api.kilo.ai/api/gateway/models",
            "models": ["kilo-auto/free"], "added_at": 100,
            "last_verified": 950, "source": "adapter",
        }],
        "providers_catalog": [{
            "provider_id": "kilo", "name": "Kilo Gateway",
            "base_url": "https://api.kilo.ai/api/gateway",
            "verification_status": "live_probed",
            "last_discovery_at": 3,
            "last_probe_at": 940, "last_probe_outcome": "ok",
            "last_probe_ok_at": 940,
            "models": [{
                "id": "kilo-auto/free", "context_length": 256000,
                "supports_tools": True, "supports_vision": False,
                "identity": "verified", "identity_checked_at": 940,
                "last_verified": 940, "probe_ok": 3, "probe_total": 3,
                "last_probe_at": 940, "last_probe_outcome": "ok",
                "added_at": 100,
            }],
        }],
    }


class TestKeylessEndpointStatus(unittest.TestCase):
    def _write(self, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(catalog, {})
            return json.loads((docs / "catalog.json").read_text())

    def test_down_tombstone_status_and_repaired_last_verified(self):
        out = self._write(_catalog())
        down = out["keyless_endpoints"][0]
        self.assertEqual(down["status"], "down")
        self.assertEqual(down["last_probe_at"], 900)
        self.assertEqual(down["last_probe_outcome"], "dead")
        self.assertIsNone(down["last_probe_ok_at"])
        # No ok probe on record: the fresh check_url stamp is gone.
        self.assertIsNone(down["last_verified"])
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_live_adapter_endpoint_status_and_stamp(self):
        out = self._write(_catalog())
        live = out["keyless_endpoints"][1]
        self.assertEqual(live["status"], "live")
        self.assertEqual(live["last_probe_at"], 940)
        self.assertEqual(live["last_probe_outcome"], "ok")
        self.assertEqual(live["last_probe_ok_at"], 940)
        self.assertEqual(live["last_verified"], 940)  # last ok probe, not sweep stamp

    def test_audit_rejects_old_shape(self):
        out = self._write(_catalog())
        down = out["keyless_endpoints"][0]
        del down["status"]
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("bad status" in p for p in problems),
                        problems)
        down["status"] = "live"
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("status=live with 0 models" in p
                            for p in problems), problems)
        down["status"] = "down"
        down["last_verified"] = 999
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("down endpoint last_verified" in p
                            for p in problems), problems)

    def test_verifier_tombstone_does_not_stamp_last_verified(self):
        catalog = {"provider_models": [], "keyless_endpoints": [{
            "name": "Pollinations Text",
            "base_url": "https://text.pollinations.ai/openai",
            "check_url": "https://text.pollinations.ai/models",
            "models": ["openai-fast"], "last_verified": 123,
        }]}
        get_resp = mock.Mock(status_code=200)
        get_resp.json.return_value = [
            {"name": "openai-fast", "tier": "anonymous"}]
        post_resp = mock.Mock(status_code=400)
        post_resp.text = "invalid model/alias"
        with mock.patch.object(verifier.requests, "get",
                               return_value=get_resp), \
                mock.patch.object(verifier.requests, "post",
                                  return_value=post_resp):
            catalog, _ = verifier.reverify_catalog(
                catalog, {"strikes": {}}, None)
        endpoint = catalog["keyless_endpoints"][0]
        self.assertEqual(endpoint["models"], [])
        self.assertEqual(endpoint["last_verified"], 123)

    def test_portal_badges_down_keyless(self):
        app = (ROOT / "docs" / "app.js").read_text(encoding="utf-8")
        self.assertIn("KEYLESS · DOWN", app)
        self.assertIn("KEYLESS · LIVE", app)


if __name__ == "__main__":
    unittest.main()
