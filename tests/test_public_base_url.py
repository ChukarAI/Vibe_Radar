"""Published base_url must stay a consumer template (2026-12-21 audit).

The live catalog's Cloudflare entry carried Radar's own account id in
base_url (accounts/<32-hex>): it leaked the id and handed every
consumer a URL their own token cannot call. The spec template
``{account}`` is what publishes; probing uses adapter extras.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers  # noqa: E402
from src.adapters.wave1 import CloudflareAdapter  # noqa: E402

CONCRETE = ("https://api.cloudflare.com/client/v4/accounts/"
            + "a" * 32 + "/ai/v1")
TEMPLATE = ("https://api.cloudflare.com/client/v4/accounts/"
            "{account}/ai/v1")


def _catalog(base_url):
    return {
        "provider_models": [],
        "keyless_endpoints": [],
        "providers_catalog": [{
            "provider_id": "cloudflare",
            "name": "Cloudflare Workers AI",
            "base_url": base_url,
            "claim_url": "https://developers.cloudflare.com/workers-ai/",
            "access_section": "truly_free",
            "requires_key": True,
            "verification_status": "catalog_listed",
            "models": [],
        }],
    }


class TestPublicBaseUrl(unittest.TestCase):
    def test_spec_publishes_template(self):
        self.assertEqual(CloudflareAdapter().spec.base_url, TEMPLATE)

    def test_repair_concrete_account_id(self):
        self.assertEqual(publishers.public_base_url(CONCRETE), TEMPLATE)
        self.assertEqual(publishers.public_base_url(TEMPLATE), TEMPLATE)
        self.assertEqual(
            publishers.public_base_url("https://api.groq.com/openai/v1"),
            "https://api.groq.com/openai/v1")
        self.assertEqual(publishers.public_base_url(None), "")

    def test_write_catalog_repairs_persisted_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(_catalog(CONCRETE), {})
            out = json.loads((docs / "catalog.json").read_text())
        entry = out["providers_catalog"][0]
        self.assertEqual(entry["base_url"], TEMPLATE)
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_audit_rejects_concrete_account_and_credential(self):
        out = {"provider_models": [], "keyless_endpoints": [],
               "providers": [], "daily_free_chain": [],
               "infra_catalog": [],
               "providers_catalog": [{
                   "provider_id": "cloudflare",
                   "base_url": CONCRETE,
                   "verification_status": "catalog_listed",
                   "last_discovery_at": None,
                   "last_probe_at": None,
                   "last_probe_outcome": None,
                   "last_probe_ok_at": None,
                   "models": [],
               }]}
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("concrete account id" in p for p in problems),
                        problems)
        out["providers_catalog"][0]["base_url"] = (
            "https://example.com/v1?api_key=secret")
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("credential parameter" in p for p in problems),
                        problems)
        out["providers_catalog"][0]["base_url"] = TEMPLATE
        self.assertEqual(publishers.audit_catalog(out), [])


if __name__ == "__main__":
    unittest.main()
