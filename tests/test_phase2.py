"""Phase 2 tests: protected router feed v2 shape, push behaviour, and
the PUBLIC_STRIP_ROUTER_FEED toggle."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers  # noqa: E402

AFFILIATES = {"url_params": {}, "sponsored": []}
NOW = int(time.time())


def _catalog():
    return {
        "provider_models": [
            {"id": "openai/gpt-x:free", "provider": "openai", "model_id": "gpt-x",
             "deal_type": "free_tier", "context_length": 1, "supports_tools": True,
             "claim_url": "https://openrouter.ai/x", "summary": "s",
             "added_at": NOW, "last_verified": NOW}
        ],
        "keyless_endpoints": [
            {"name": "Pollinations Text", "base_url": "https://text.pollinations.ai/openai",
             "provider": "pollinations", "models": ["openai"], "added_at": NOW,
             "last_verified": NOW}
        ],
        "providers_catalog": [
            {
                "provider_id": "groq", "name": "Groq",
                "base_url": "https://api.groq.com/openai/v1", "trust_tier": "A",
                "access_section": "truly_free", "requires_key": True,
                "claim_url": "https://console.groq.com",
                "verification_status": "live_probed",
                "models": [{
                    "id": "openai/gpt-oss-120b", "context_length": 1,
                    "supports_tools": True, "role_hint": "chat",
                    "identity": "verified", "identity_checked_at": NOW,
                    "identity_notes": None, "added_at": NOW, "last_verified": NOW,
                }],
            },
            {
                "provider_id": "aihubmix", "name": "AiHubMix",
                "base_url": "https://aihubmix.com/v1", "trust_tier": "B",
                "access_section": "card_or_deposit", "requires_key": False,
                "claim_url": "https://aihubmix.com",
                "verification_status": "catalog_listed",
                "models": [{
                    "id": "qwen/qwen3-8b:free", "context_length": 1,
                    "supports_tools": False, "role_hint": "chat",
                    "identity": "unknown", "identity_checked_at": None,
                    "identity_notes": None, "added_at": NOW, "last_verified": None,
                }],
            },
            {
                "provider_id": "bai", "name": "B.AI (Bank of AI)",
                "base_url": "https://api.b.ai/v1", "trust_tier": "B",
                "access_section": "truly_free", "requires_key": True,
                "claim_url": "https://b.ai",
                "verification_status": "live_probed",
                "models": [],  # watch with no live promo yet -> not in free
            },
        ],
    }


class TestRouterFeedShape(unittest.TestCase):
    def test_feed_v2_sections(self):
        feed = publishers.build_router_feed(_catalog(), AFFILIATES)
        self.assertEqual(feed["schema_version"], 2)
        self.assertIsInstance(feed["generated_at"], int)
        self.assertIn("updated_at", feed)
        free = feed["sections"]["free"]
        offers = feed["sections"]["offers"]
        self.assertEqual([p["provider_id"] for p in free], ["groq"])
        self.assertEqual([p["provider_id"] for p in offers], ["aihubmix"])
        # B.AI watch with zero live promos is NOT in the free section.
        self.assertNotIn("bai", [p["provider_id"] for p in free])
        card = free[0]
        for field in ("provider_id", "name", "base_url", "wire_format",
                      "requires_key", "trust_tier", "access_section",
                      "verification_status", "claim_url", "direct_url",
                      "has_affiliate", "category", "models"):
            self.assertIn(field, card)
        self.assertEqual(card["wire_format"], "openai_compat")
        model = card["models"][0]
        for field in ("id", "context_length", "supports_tools", "role_hint",
                      "billing", "tiers", "limits", "identity",
                      "identity_checked_at", "identity_notes", "last_verified"):
            self.assertIn(field, model)
        self.assertEqual(feed["legacy_openrouter_models"][0]["id"], "openai/gpt-x:free")
        self.assertEqual(feed["keyless_endpoints"][0]["name"], "Pollinations Text")


class TestRouterFeedPush(unittest.TestCase):
    def test_skip_when_unset(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RADAR_WORKER_URL", None)
            os.environ.pop("RADAR_INGEST_TOKEN", None)
            self.assertTrue(publishers.push_router_feed_to_worker({"schema_version": 2}))

    def test_valid_put_with_bearer(self):
        captured = {}
        resp = mock.Mock(status_code=200, text="ok")

        def fake_put(url, headers=None, json=None, timeout=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return resp

        payload = {"schema_version": 2}
        with mock.patch.dict(os.environ, {
            "RADAR_WORKER_URL": "https://worker.example.dev/",
            "RADAR_INGEST_TOKEN": "t0k3n",
        }), mock.patch("src.publishers.requests.put", side_effect=fake_put):
            self.assertTrue(publishers.push_router_feed_to_worker(payload))
        self.assertEqual(captured["url"],
                         "https://worker.example.dev/v1/internal/router-feed")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer t0k3n")
        self.assertEqual(captured["json"], payload)

    def test_retry_once_on_5xx_then_success(self):
        calls = {"n": 0}

        def fake_put(url, headers=None, json=None, timeout=None):
            calls["n"] += 1
            return mock.Mock(status_code=502 if calls["n"] == 1 else 200, text="")

        with mock.patch.dict(os.environ, {
            "RADAR_WORKER_URL": "https://worker.example.dev",
            "RADAR_INGEST_TOKEN": "t0k3n",
        }), mock.patch("src.publishers.requests.put", side_effect=fake_put), \
             mock.patch("src.publishers.time.sleep"):
            self.assertTrue(publishers.push_router_feed_to_worker({"schema_version": 2}))
        self.assertEqual(calls["n"], 2)

    def test_non_fatal_on_persistent_error(self):
        with mock.patch.dict(os.environ, {
            "RADAR_WORKER_URL": "https://worker.example.dev",
            "RADAR_INGEST_TOKEN": "t0k3n",
        }), mock.patch("src.publishers.requests.put",
                       return_value=mock.Mock(status_code=500, text="boom")), \
             mock.patch("src.publishers.time.sleep"):
            self.assertFalse(publishers.push_router_feed_to_worker({"schema_version": 2}))


class TestPublicStripToggle(unittest.TestCase):
    def _write(self, strip):
        catalog = _catalog()
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            env = {"PUBLIC_STRIP_ROUTER_FEED": strip}
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(config, "DOCS_DIR", docs), \
                 mock.patch.object(config, "CATALOG_PATH", docs / "catalog.json"):
                publishers.write_catalog(catalog, AFFILIATES)
                return json.loads((docs / "catalog.json").read_text())

    def test_strip_1_omits_routing_fields(self):
        out = self._write("1")
        for provider in out["providers_catalog"]:
            self.assertNotIn("base_url", provider)
            self.assertNotIn("wire_format", provider)
        # Human-facing fields survive the strip.
        self.assertIn("claim_url", out["providers_catalog"][0])

    def test_strip_0_keeps_routing_fields(self):
        out = self._write("0")
        self.assertEqual(out["providers_catalog"][0]["base_url"],
                         "https://api.groq.com/openai/v1")
        self.assertEqual(out["providers_catalog"][0]["wire_format"], "openai_compat")


if __name__ == "__main__":
    unittest.main()
