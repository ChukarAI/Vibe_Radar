"""daily_free_chain order = fallback walk order (2026-12-23).

Live audit: the chain inherited the alphabetical provider_models
order, so the 1.7B liquid/lfm-3 headed the fallback walk and the
550B nemotron-3-ultra sat third, purely because "liquid" < "nvidia".
The chain now ranks by proven quality_score desc, unproven models
behind every proven one, ties/tail by success_rate desc then
latency_p50_ms asc. audit_catalog recomputes the chain through the
same function, so a stale alphabetical chain is hard-rejected.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.model_identity import is_alias_id  # noqa: E402
from src.publishers import audit_catalog, daily_free_chain  # noqa: E402


def model(model_id, quality=None, success=None, latency=None):
    return {"id": model_id, "quality_score": quality,
            "success_rate": success, "latency_p50_ms": latency}


class TestChainOrder(unittest.TestCase):
    def test_proven_quality_first_not_alphabetical(self):
        chain = daily_free_chain([
            model("liquid/lfm-3-1.7b:free", None, 1.0, 333),
            model("nvidia/nemotron-3-ultra-550b-a55b:free", 0.5385, 1.0, 462),
            model("nvidia/nemotron-3.5-lightning:free", 0.4305, 1.0, 300),
        ])
        self.assertEqual(chain, [
            "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free",
            "openrouter/nvidia/nemotron-3.5-lightning:free",
            "openrouter/liquid/lfm-3-1.7b:free",
        ])

    def test_unproven_never_ahead_of_proven_even_if_fast(self):
        chain = daily_free_chain([
            model("a/fast-unknown:free", None, 1.0, 50),
            model("b/slow-proven:free", 0.1, 0.5, 9000),
        ])
        self.assertEqual(chain[0], "openrouter/b/slow-proven:free")

    def test_unproven_tail_by_success_then_latency(self):
        chain = daily_free_chain([
            model("a/slow:free", None, 1.0, 900),
            model("b/flaky-fast:free", None, 0.5, 100),
            model("c/fast:free", None, 1.0, 200),
            model("d/unmeasured:free", None, None, None),
        ])
        self.assertEqual(chain, [
            "openrouter/c/fast:free",
            "openrouter/a/slow:free",
            "openrouter/b/flaky-fast:free",
            "openrouter/d/unmeasured:free",
        ])

    def test_fully_unmeasured_keeps_input_order(self):
        chain = daily_free_chain([
            {"id": "~acme/orbit-latest:free"},
            {"id": "google/gemma-4-31b-it:free"},
        ])
        self.assertEqual(chain, [
            "openrouter/~acme/orbit-latest:free",
            "openrouter/google/gemma-4-31b-it:free",
        ])

    def test_alias_dedupe_still_applies_before_ranking(self):
        chain = daily_free_chain([
            model("~z-ai/glm-latest:free", None, 1.0, 100),
            model("z-ai/glm-5.3:free", 0.6, 1.0, 500),
        ])
        self.assertEqual(chain, ["openrouter/z-ai/glm-5.3:free"])


class TestAuditChainOrder(unittest.TestCase):
    def _catalog(self, chain):
        def entry(model_id, canonical, quality):
            return {"id": model_id, "canonical_id": canonical,
                    "is_alias": is_alias_id(model_id),
                    "canonical_siblings": [], "free": True,
                    "price_micros": 0, "context_length": 0,
                    "supports_tools": None, "supports_vision": None,
                    "upstream_listed": None, "upstream_delisted_since": None, "identity": "verified",
                    "identity_phase2_at": None,
                    "role_hint": "chat", "probe_ok": 1, "probe_total": 1,
                    "success_rate": 1.0, "latency_p50_ms": 100,
                    "samples": 1,
                    "quality_score": quality,
                    "tier": "standard" if quality else None,
                    "quality_source": "lmarena:test@2026-12-20"
                    if quality else None,
                    "latency_measured_at": None, "latency_samples": [100]}
        entries = [entry("a/weak:free", "weak", None),
                   entry("b/strong:free", "strong", 0.6)]
        return {"provider_models": entries,
                "daily_free_chain": chain, "keyless_endpoints": [],
                "providers_catalog": [],
                "providers": [{"id": "openrouter", "models": [
                    {"id": e["id"], "context": 0,
                     "supports_tools": False, "role_hint": "chat"}
                    for e in entries]}]}

    def test_quality_ordered_chain_audits_clean(self):
        problems = audit_catalog(self._catalog(
            ["openrouter/b/strong:free", "openrouter/a/weak:free"]))
        self.assertEqual(problems, [])

    def test_alphabetical_chain_rejected(self):
        problems = audit_catalog(self._catalog(
            ["openrouter/a/weak:free", "openrouter/b/strong:free"]))
        self.assertTrue(any("daily_free_chain" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
