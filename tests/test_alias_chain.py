"""Alias dedupe in daily_free_chain + is_alias flag (2026-12-20).

Live chain had 11 slots, 2 of them rolling aliases
(~recursive/flint-latest:free, ~z-ai/glm-latest:free) resolving to
families whose concrete siblings (recursive/flint-v1.1:free,
z-ai/glm-5.3:free) were already in the chain: a fallback walk would
try the same underlying model twice, and the alias copy carries no
tier/quality. Aliases stay published as real routes; only the chain
dedupes, and only when a concrete sibling exists.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.model_identity import is_alias_id  # noqa: E402
from src.publishers import audit_catalog, daily_free_chain  # noqa: E402


def models(*ids):
    return [{"id": i} for i in ids]


class TestIsAliasId(unittest.TestCase):
    def test_tilde_prefix(self):
        self.assertTrue(is_alias_id("~z-ai/glm-latest:free"))
        self.assertFalse(is_alias_id("z-ai/glm-5.3:free"))
        self.assertFalse(is_alias_id("mistral-large-latest"))
        self.assertFalse(is_alias_id(""))


class TestDailyFreeChain(unittest.TestCase):
    def test_alias_with_concrete_sibling_deduped(self):
        chain = daily_free_chain(models(
            "z-ai/glm-5.3:free", "~z-ai/glm-latest:free",
            "recursive/flint-v1.1:free", "~recursive/flint-latest:free"))
        self.assertEqual(chain, ["openrouter/z-ai/glm-5.3:free",
                                 "openrouter/recursive/flint-v1.1:free"])

    def test_alias_without_sibling_stays(self):
        chain = daily_free_chain(models("~acme/orbit-latest:free",
                                        "google/gemma-4-31b-it:free"))
        self.assertEqual(chain, ["openrouter/~acme/orbit-latest:free",
                                 "openrouter/google/gemma-4-31b-it:free"])

    def test_other_vendor_same_stem_does_not_dedupe(self):
        chain = daily_free_chain(models("other/glm-5.3:free",
                                        "~z-ai/glm-latest:free"))
        self.assertEqual(len(chain), 2)

    def test_non_latest_alias_stays(self):
        chain = daily_free_chain(models("z-ai/glm-5.3:free",
                                        "~z-ai/glm-fast:free"))
        self.assertEqual(len(chain), 2)

    def test_no_alias_unchanged(self):
        chain = daily_free_chain(models("a/b:free", "c/d:free"))
        self.assertEqual(chain, ["openrouter/a/b:free",
                                 "openrouter/c/d:free"])


class TestAuditAlias(unittest.TestCase):
    def _catalog(self, chain):
        def entry(model_id, canonical):
            return {"id": model_id, "canonical_id": canonical,
                    "is_alias": is_alias_id(model_id),
                    "canonical_siblings": [], "free": True,
                    "price_micros": 0, "context_length": 0,
                    "supports_tools": None, "supports_vision": None,
                    "upstream_listed": None, "upstream_delisted_since": None, "identity": "verified",
                    "identity_phase2_at": None,
                    "role_hint": "chat", "probe_ok": 0, "probe_total": 0,
                    "latency_measured_at": None, "latency_samples": []}
        return {"provider_models": [entry("z-ai/glm-5.3:free", "glm-5-3"),
                                    entry("~z-ai/glm-latest:free",
                                          "glm-latest")],
                "daily_free_chain": chain, "keyless_endpoints": [],
                "providers_catalog": [],
                "providers": [{"id": "openrouter", "models": [
                    {"id": "z-ai/glm-5.3:free", "context": 0,
                     "supports_tools": False, "role_hint": "chat"},
                    {"id": "~z-ai/glm-latest:free", "context": 0,
                     "supports_tools": False, "role_hint": "chat"}]}]}

    def test_deduped_chain_audits_clean(self):
        problems = audit_catalog(
            self._catalog(["openrouter/z-ai/glm-5.3:free"]))
        self.assertEqual(problems, [])

    def test_alias_in_chain_rejected(self):
        problems = audit_catalog(self._catalog(
            ["openrouter/z-ai/glm-5.3:free",
             "openrouter/~z-ai/glm-latest:free"]))
        self.assertTrue(any("daily_free_chain" in p for p in problems))

    def test_wrong_is_alias_flag_rejected(self):
        catalog = self._catalog(["openrouter/z-ai/glm-5.3:free"])
        catalog["provider_models"][1]["is_alias"] = False
        problems = audit_catalog(catalog)
        self.assertTrue(any("is_alias" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
