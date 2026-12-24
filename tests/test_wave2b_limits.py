"""Wave 2b: verified limits/billing fill + supports_vision (2026-12-18).

Every numeric limit below comes from the sourced research in
vibe-radar-limits-research (docs-verified or tagged reported); providers
that publish nothing keep honest nulls.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config
from src.adapters.openai_compat import _supports_vision as adapter_vision
from src.adapters.registry import build_adapters
from src.extractor import normalize_limits
from src.sources import _supports_vision as or_vision

SPECS = {a.spec.provider_id: a.spec for a in build_adapters()}


def limits(pid):
    return normalize_limits(SPECS[pid].default_limits)



class Wave2bLimits(unittest.TestCase):
    def test_docs_verified_limits_transcribed(self):
        assert limits("requesty")["rpm"] == 20 and limits("requesty")["rpd"] == 200
        assert limits("groq")["rpm"] == 10 and limits("groq")["rpd"] == 100
        assert limits("groq")["tpd"] == 200000
        assert limits("cloudflare")["rpm"] == 300
        assert limits("cloudflare")["limit_basis"] == "credits"
        assert limits("nvidia")["rpm"] == 40
        assert limits("bazaarlink")["rpd"] == 60
        assert limits("bazaarlink")["concurrency"] == 2
        assert limits("airforce")["rpm"] == 1 and limits("airforce")["rpd"] == 1000
        assert limits("agnes")["rpm"] == 20
        assert limits("tokenharbor")["rpm"] == 60
        assert limits("cerebras")["tpd"] == 1000000
        for pid in ("requesty", "groq", "cloudflare", "nvidia", "bazaarlink",
                    "airforce", "agnes", "tokenharbor", "cerebras"):
            assert limits(pid)["limit_source"] == "docs", pid



    def test_stale_limits_corrected(self):
        nara = limits("nararouter")  # Tier 0, not post-top-up Tier 1
        assert nara["rpm"] == 30 and nara["tpd"] == 3000000
        assert nara["concurrency"] == 2
        gemini = limits("gemini")  # numeric limits unpublished in docs
        assert gemini["rpm"] is None and gemini["rpd"] is None



    def test_unpublished_limits_stay_null(self):
        for pid in ("zai", "llm7", "cline", "tokenra"):
            lim = limits(pid)
            assert lim["rpm"] is None and lim["rpd"] is None, pid
            assert lim["tpm"] is None and lim["tpd"] is None, pid



    def test_hourly_caps_and_one_time_grants(self):
        # 2026-12-20: rph/grant_tokens_total/limit_note additive fields for
        # docs-verified numbers the periodic schema could not carry.
        kilo = limits("kilo")  # docs: 200/hour/IP anonymous only
        assert kilo["rph"] == 200 and kilo["rpd"] is None  # never derive rpd
        assert "anonymous" in kilo["limit_note"]
        assert "unpublished" in kilo["limit_note"]  # signed-in numeric
        harbor = limits("tokenharbor")
        assert harbor["rpm"] == 60 and harbor["rph"] == 1800
        dahl = limits("dahl")  # docs: 100M one-time signup grant
        assert dahl["grant_tokens_total"] == 100000000
        assert dahl["tpd"] is None and dahl["limit_source"] == "docs"
        atria = limits("atria")  # reported only, never docs
        assert atria["grant_tokens_total"] == 100000000
        assert atria["limit_source"] == "reported"
        for pid in ("gemini", "zai", "llm7", "cline"):
            assert limits(pid)["rph"] is None, pid
            assert limits(pid)["grant_tokens_total"] is None, pid



    def test_limits_audit_rejects_bad_values(self):
        from src.publishers import audit_catalog
        base = {"id": "x", "canonical_id": "x", "free": True,
                "price_micros": 0, "context_length": 0,
                "supports_tools": None, "supports_vision": None,
                "upstream_listed": None, "upstream_delisted_since": None, "identity": "unknown",
                "identity_phase2_at": None,
                "role_hint": "chat", "is_alias": False,
                "canonical_siblings": [],
                "last_probe_at": None, "last_probe_outcome": None,
                "probe_ok": 0, "probe_total": 0,
                "latency_measured_at": None, "latency_samples": []}
        good = {"provider_models": [dict(base, limits={
            "rph": 200, "grant_tokens_total": 100, "limit_note": "anon"})],
            "daily_free_chain": ["openrouter/x"],
            "providers": [{"id": "openrouter", "models": [
                {"id": "x", "context": 0, "supports_tools": False,
                 "role_hint": "chat"}]}]}
        assert audit_catalog(good) == []
        bad = {"provider_models": [dict(base, limits={"rph": -1})],
               "daily_free_chain": ["openrouter/x"]}
        assert any("limits.rph" in p for p in audit_catalog(bad))
        bad2 = {"provider_models": [dict(base, limits={"limit_note": 5})],
                "daily_free_chain": ["openrouter/x"]}
        assert any("limit_note" in p for p in audit_catalog(bad2))



    def test_cline_free_not_via_api(self):
        # Docs 2026-12-16: free usage is IDE/CLI only.
        assert SPECS["cline"].access_section == "credits_only"



    def test_openrouter_and_pollinations_stated_limits(self):
        assert config.OPENROUTER_FREE_LIMITS["rpm"] == 20
        assert config.OPENROUTER_FREE_LIMITS["rpd"] == 50
        assert config.POLLINATIONS_ANON_LIMITS["rpd"] == 100
        assert config.POLLINATIONS_ANON_LIMITS["concurrency"] == 1



    def test_supports_vision_only_when_stated(self):
        assert or_vision({"architecture": {"input_modalities": ["text", "image"]}}) is True
        assert or_vision({"architecture": {"input_modalities": ["text"]}}) is False
        assert or_vision({}) is None
        assert adapter_vision({"vision": True}) is True
        assert adapter_vision({"input_modalities": ["text"]}) is False
        assert adapter_vision({"id": "some-vl-model"}) is None  # never name-guessed



if __name__ == "__main__":
    unittest.main()


class KenariAdapterTest(unittest.TestCase):
    def test_marker_and_limits(self):
        from src.adapters.wave2 import KenariAdapter
        self.assertTrue(KenariAdapter._is_free(
            {"id": "x:free", "pricing": {"free": True}}))
        self.assertFalse(KenariAdapter._is_free(
            {"id": "claude-fable-5", "pricing": {"free": False}}))
        spec = SPECS["kenari"]
        self.assertTrue(spec.requires_key)
        self.assertTrue(spec.keyless_fallback)
        self.assertEqual(limits("kenari")["rpm"], 5)
        self.assertEqual(limits("kenari")["rpd"], 50)
