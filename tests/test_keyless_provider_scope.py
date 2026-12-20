"""Keyless enrichment is provider-scoped (2026-12-20 audit).

Live bug: keyless models were enriched from the FIRST providers_catalog
entry with the same model id, regardless of provider. Kilo serves the
same ids as OpenRouter, so 6/7 Kilo keyless models carried OpenRouter
identity/latency (kilo's suspect ~recursive/flint-latest published as
verified); LLM7 shares colon tags with Ollama, so 2/3 LLM7 keyless
models published unknown/context 0 instead of verified. Enrichment now
resolves the endpoint's own provider (provider_id, exact base_url, or
an id unique to one provider) and the audit rejects a keyless copy
whose evidence disagrees with its own provider's entry.

Same wave: canonical_model_id strips the free marker repeatedly —
double-marked ids (nemotron-3.5-lightning-free:free) split one model
into two canonical groups.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers  # noqa: E402
from src.model_identity import canonical_model_id  # noqa: E402


def _model(mid, identity, latency, verified, ctx):
    return {"id": mid, "context_length": ctx, "supports_tools": True,
            "supports_vision": False, "identity": identity,
            "identity_checked_at": verified, "latency_ms": latency,
            "last_verified": verified, "probe_ok": 1, "probe_total": 1,
            "last_probe_at": verified, "last_probe_outcome": "ok"}


def _catalog():
    shared = "recursive/flint-v1.1:free"
    return {
        "provider_models": [],
        "keyless_endpoints": [{
            "name": "Kilo Gateway",
            "base_url": "https://api.kilo.ai/api/gateway",
            "check_url": "https://api.kilo.ai/api/gateway/models",
            "models": [shared, "kilo-auto/free"],
        }, {
            "name": "LLM7", "provider_id": "llm7",
            "base_url": "https://api.llm7.io/v1",
            "check_url": "https://api.llm7.io/v1/models",
            "models": ["gemma4:31b"],
        }, {
            "name": "Mystery", "base_url": "https://example.invalid/v1",
            "models": [shared],
        }],
        "providers_catalog": [{
            "provider_id": "openrouter", "name": "OpenRouter",
            "base_url": "https://openrouter.ai/api/v1",
            "verification_status": "live_probed", "last_discovery_at": 3,
            "models": [_model(shared, "verified", 535, 100, 262144)],
        }, {
            "provider_id": "ollama", "name": "Ollama",
            "base_url": "https://ollama.com/v1",
            "verification_status": "catalog_listed",
            "last_discovery_at": 3,
            "models": [_model("gemma4:31b", "unknown", None, None, 0)],
        }, {
            "provider_id": "kilo", "name": "Kilo Gateway",
            "base_url": "https://api.kilo.ai/api/gateway",
            "verification_status": "live_probed", "last_discovery_at": 3,
            "models": [_model(shared, "suspect", 2159, 200, 262144),
                       _model("kilo-auto/free", "suspect", 817, 200,
                              256000)],
        }, {
            "provider_id": "llm7", "name": "LLM7",
            "base_url": "https://api.llm7.io/v1",
            "verification_status": "live_probed", "last_discovery_at": 3,
            "models": [_model("gemma4:31b", "verified", 596, 300,
                              256000)],
        }],
    }


class TestKeylessProviderScope(unittest.TestCase):
    def _write(self, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(catalog, {})
            return json.loads((docs / "catalog.json").read_text())

    def test_base_url_resolution_uses_own_provider_evidence(self):
        out = self._write(_catalog())
        kilo = out["keyless_endpoints"][0]
        self.assertEqual(kilo["provider_id"], "kilo")
        flint = kilo["models"][0]
        self.assertEqual(flint["identity"], "suspect")
        self.assertEqual(flint["latency_ms"], 2159)
        self.assertEqual(flint["last_verified"], 200)
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_provider_id_resolution_beats_first_match(self):
        out = self._write(_catalog())
        gemma = out["keyless_endpoints"][1]["models"][0]
        self.assertEqual(gemma["identity"], "verified")
        self.assertEqual(gemma["context_length"], 256000)
        self.assertEqual(gemma["latency_ms"], 596)

    def test_unresolved_endpoint_never_borrows_evidence(self):
        out = self._write(_catalog())
        mystery = out["keyless_endpoints"][2]["models"][0]
        self.assertEqual(mystery["identity"], "unknown")
        self.assertIsNone(mystery["latency_ms"])
        self.assertNotIn("provider_id", out["keyless_endpoints"][2])

    def test_audit_rejects_borrowed_keyless_evidence(self):
        out = self._write(_catalog())
        out["keyless_endpoints"][0]["models"][0]["identity"] = "verified"
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("keyless/Kilo Gateway" in p
                            and "identity" in p for p in problems),
                        problems)


class TestCanonicalDoubleFree(unittest.TestCase):
    def test_double_marked_ids_fold_with_single_marked(self):
        self.assertEqual(
            canonical_model_id("nvidia/nemotron-3.5-lightning-free:free"),
            canonical_model_id("nemotron-3.5-lightning-free"))
        self.assertEqual(
            canonical_model_id("nvidia/nemotron-3.5-lightning-free:free"),
            "nemotron-3-5-lightning")
        self.assertEqual(
            canonical_model_id("deepseek/deepseek-flash-free:free"),
            "deepseek-flash")

    def test_generic_aliases_still_never_fold(self):
        self.assertEqual(canonical_model_id("openrouter/free"),
                         "openrouter-free")
        self.assertEqual(canonical_model_id("auto:free"), "auto-free")
        self.assertEqual(canonical_model_id("kilo-auto/free"),
                         "kilo-auto-free")


if __name__ == "__main__":
    unittest.main()
