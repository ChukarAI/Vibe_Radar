"""Wave 1 ecosystem fields: canonical_id + probe latency publishing."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, multi, publishers  # noqa: E402
from src.model_identity import canonical_model_id  # noqa: E402


class TestCanonicalId(unittest.TestCase):
    def test_same_model_folds_across_providers(self):
        cases = {
            "z-ai/glm-5.3:free": "glm-5-3",
            "@cf/zai-org/glm-5.3": "glm-5-3",
            "GLM-5.3": "glm-5-3",
            "glm-5.3-free": "glm-5-3",
            "glm-5-3:free": "glm-5-3",
            "poolside/laguna-xs-2.1": "laguna-xs-2-1",
            "laguna-xs-2-1:free": "laguna-xs-2-1",
            "google/gemma-4-31b-it:free": "gemma-4-31b-it",
            "gemma-4-31B-it": "gemma-4-31b-it",
            "~z-ai/glm-latest:free": "glm-latest",
            "deepseek/deepseek-v4.1-flash-1214-free": "deepseek-v4-1-flash-1214",
        }
        for raw, expected in cases.items():
            self.assertEqual(canonical_model_id(raw), expected, raw)

    def test_snapshot_suffix_kept_distinct(self):
        self.assertNotEqual(
            canonical_model_id("deepseek/deepseek-v4.1-flash-1214-free"),
            canonical_model_id("deepseek/deepseek-v4.1-flash"))

    def test_auto_router_aliases_do_not_fold_together(self):
        self.assertEqual(canonical_model_id("openrouter/free"), "openrouter-free")
        self.assertEqual(canonical_model_id("kilo-auto/free"), "kilo-auto-free")
        self.assertNotEqual(canonical_model_id("openrouter/free"),
                            canonical_model_id("kilo-auto/free"))


class TestLatencyPublishing(unittest.TestCase):
    def test_refresh_from_probe_stamps_latency(self):
        entry = {"id": "m", "identity": "unknown"}
        spec = mock.Mock(trust_tier="A")
        multi._refresh_from_probe(
            entry, spec,
            {"supports_tools": True, "measured_limits": {},
             "latency_ms": 812.6},
            now=1000)
        self.assertEqual(entry["latency_ms"], 813)
        self.assertEqual(entry["latency_measured_at"], 1000)
        self.assertEqual(entry["last_verified"], 1000)

    def test_write_catalog_round_trips_new_fields(self):
        import json
        import tempfile

        catalog = {
            "provider_models": [],
            "keyless_endpoints": [],
            "providers_catalog": [{
                "provider_id": "groq", "name": "Groq",
                "base_url": "https://api.groq.com/openai/v1",
                "verification_status": "live_probed",
                "models": [{"id": "openai/gpt-oss-120b",
                            "latency_ms": 450,
                            "latency_measured_at": 999}],
            }],
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "catalog.json"
            with mock.patch.object(config, "CATALOG_PATH", path):
                publishers.write_catalog(catalog, {})
            written = json.loads(path.read_text())
        model = written["providers_catalog"][0]["models"][0]
        self.assertEqual(model["canonical_id"], "gpt-oss-120b")
        self.assertEqual(model["latency_ms"], 450)
        self.assertEqual(model["latency_measured_at"], 999)

    def test_router_card_carries_new_fields(self):
        provider = {
            "provider_id": "groq", "name": "Groq",
            "models": [{"id": "openai/gpt-oss-120b", "latency_ms": 450,
                        "latency_measured_at": 999}],
        }
        card = publishers._router_provider_card(provider, {})
        model = card["models"][0]
        self.assertEqual(model["canonical_id"], "gpt-oss-120b")
        self.assertEqual(model["latency_ms"], 450)


if __name__ == "__main__":
    unittest.main()
