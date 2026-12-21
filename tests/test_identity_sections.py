"""Identity completeness across Router-read sections (2026-12-20).

Live audit: identity was on 188/188 providers_catalog models but
0/12 provider_models and 0/12 keyless models — the two sections
Router actually reads could not see a suspect identity, although
the README contract promises identity in all three. provider_models
is built from persisted OpenRouter records that never carried
identity; keyless models were enriched with health only. Both now
enrich from the providers_catalog entry, missing identity publishes
as honest "unknown", and the publish audit rejects absent identity.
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
        "provider_models": [{
            "id": "z-ai/glm-5.3:free", "provider": "z-ai",
            "context_length": 1048576, "supports_tools": True,
            "claim_url": "https://openrouter.ai/z-ai/glm-5.3:free",
            "summary": "GLM (free) is now free on OpenRouter "
                       "(1,048,576 ctx, tools: yes).",
            "added_at": 1, "last_verified": 2,
            "probe_ok": 1, "probe_total": 1,
        }, {
            "id": "liquid/lfm-3-1.7b:free", "provider": "liquid",
            "context_length": 262144, "supports_tools": False,
            "claim_url": "https://openrouter.ai/liquid/lfm-3-1.7b:free",
            "summary": "LFM (free) is now free on OpenRouter "
                       "(262,144 ctx, tools: no).",
            "added_at": 1, "last_verified": 2,
        }],
        "keyless_endpoints": [{
            "name": "Kilo Gateway", "base_url": "https://api.kilo.ai",
            "check_url": "https://api.kilo.ai/models",
            "models": [{"id": "kilo-auto/free"}],
        }],
        "providers_catalog": [{
            "provider_id": "openrouter", "name": "OpenRouter",
            "base_url": "https://openrouter.ai/api/v1",
            "verification_status": "live_probed",
            "last_discovery_at": 3,
            "models": [{
                "id": "z-ai/glm-5.3:free", "context_length": 1048576,
                "supports_tools": True, "identity": "suspect",
                "identity_checked_at": 10, "identity_attempted_at": 11,
                "identity_notes": "echoed model 'glm-5.3' != requested",
                "probe_ok": 4, "probe_total": 5,
                "last_probe_at": 12, "last_probe_outcome": "ok",
            }],
        }, {
            "provider_id": "kilo", "name": "Kilo Gateway",
            "base_url": "https://api.kilo.ai/api/gateway",
            "verification_status": "live_probed",
            "last_discovery_at": 3,
            "models": [{
                "id": "kilo-auto/free", "context_length": 256000,
                "supports_tools": False, "identity": "suspect",
                "identity_checked_at": 20,
                "identity_notes": "canary answer missing '63'",
                "probe_ok": 2, "probe_total": 2,
                "last_probe_at": 21, "last_probe_outcome": "ok",
            }],
        }],
    }


class TestIdentitySections(unittest.TestCase):
    def _write(self, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(catalog, {})
            return json.loads((docs / "catalog.json").read_text())

    def test_provider_models_carry_identity_from_catalog_entry(self):
        out = self._write(_catalog())
        by_id = {m["id"]: m for m in out["provider_models"]}
        glm = by_id["z-ai/glm-5.3:free"]
        self.assertEqual(glm["identity"], "suspect")
        self.assertEqual(glm["identity_checked_at"], 10)
        self.assertEqual(glm["identity_attempted_at"], 11)
        self.assertIn("echoed model", glm["identity_notes"])
        # Catalog entry counters win over the persisted record's.
        self.assertEqual((glm["probe_ok"], glm["probe_total"]), (4, 5))
        self.assertIn("upstream_listed", glm)
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_missing_entry_publishes_honest_unknown(self):
        out = self._write(_catalog())
        by_id = {m["id"]: m for m in out["provider_models"]}
        lfm = by_id["liquid/lfm-3-1.7b:free"]
        self.assertEqual(lfm["identity"], "unknown")
        self.assertIsNone(lfm["identity_notes"])
        self.assertEqual((lfm["probe_ok"], lfm["probe_total"]), (0, 0))

    def test_keyless_models_carry_identity(self):
        out = self._write(_catalog())
        model = out["keyless_endpoints"][0]["models"][0]
        self.assertEqual(model["identity"], "suspect")
        self.assertEqual(model["identity_checked_at"], 20)
        self.assertEqual((model["probe_ok"], model["probe_total"]), (2, 2))

    def test_role_hint_and_latency_carried(self):
        catalog = _catalog()
        catalog["providers_catalog"][0]["models"][0]["latency_ms"] = 321
        catalog["providers_catalog"][1]["models"][0]["last_verified"] = 22
        catalog["providers_catalog"][1]["models"][0]["last_probe_at"] = 22
        out = self._write(catalog)
        by_id = {m["id"]: m for m in out["provider_models"]}
        # Derived from the id when the entry does not state it.
        self.assertEqual(by_id["z-ai/glm-5.3:free"]["role_hint"], "chat")
        self.assertEqual(by_id["z-ai/glm-5.3:free"]["latency_ms"], 321)
        keyless = out["keyless_endpoints"][0]["models"][0]
        self.assertEqual(keyless["role_hint"], "chat")
        self.assertEqual(keyless["last_verified"], 22)
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_audit_rejects_absent_identity(self):
        out = self._write(_catalog())
        del out["provider_models"][0]["identity"]
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("bad identity" in p for p in problems),
                        problems)


if __name__ == "__main__":
    unittest.main()
