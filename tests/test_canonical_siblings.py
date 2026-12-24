"""Same-provider duplicate canonical routes (2026-12-20).

Live audit: BazaarLink publishes 3 pairs of routes to one canonical
model (beam-contributor, glyph-cluster, nemotron-3-5-lightning) —
a zero-priced bare id plus a vendor ``:free`` "Rate-limited free
tier" route. Both are real routes and stay published, but they now
carry ``canonical_siblings`` so a Router fallback walk can dedupe
per provider+canonical instead of trying the same model twice
through the same provider/key. Stamp is derived at publish time in
every section (provider_models, keyless, providers_catalog, router
feed) and audit_catalog recomputes it exactly.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.publishers import (  # noqa: E402
    _router_provider_card, audit_catalog, canonical_siblings)


def entry(model_id, canonical, siblings):
    return {"id": model_id, "canonical_id": canonical,
            "is_alias": False, "canonical_siblings": siblings,
            "free": True, "price_micros": 0, "context_length": 0,
            "supports_tools": None, "supports_vision": None,
            "upstream_listed": None, "upstream_delisted_since": None, "identity": "unknown",
            "identity_phase2_at": None,
            "role_hint": "chat", "probe_ok": 0, "probe_total": 0,
            "latency_measured_at": None, "latency_samples": []}


class TestCanonicalSiblings(unittest.TestCase):
    def test_bazaarlink_pairs(self):
        models = [{"id": i} for i in (
            "beam-contributor", "reflection/beam-contributor:free",
            "glyph-cluster", "stealth/glyph-cluster:free",
            "auto:free")]
        siblings = canonical_siblings(models)
        self.assertEqual(siblings["beam-contributor"],
                         ["reflection/beam-contributor:free"])
        self.assertEqual(siblings["reflection/beam-contributor:free"],
                         ["beam-contributor"])
        self.assertEqual(siblings["glyph-cluster"],
                         ["stealth/glyph-cluster:free"])
        self.assertEqual(siblings["auto:free"], [])

    def test_triple_route_sorted_no_self(self):
        siblings = canonical_siblings(
            [{"id": i} for i in ("c/model:free", "model", "a/model-free")])
        self.assertEqual(siblings["model"],
                         ["a/model-free", "c/model:free"])

    def test_audit_accepts_exact_and_rejects_stale(self):
        catalog = {
            "provider_models": [], "daily_free_chain": [],
            "keyless_endpoints": [],
            "providers_catalog": [{
                "provider_id": "bazaarlink",
                "verification_status": "catalog_listed",
                "last_discovery_at": 1797775145,
                "last_probe_at": None, "last_probe_outcome": None,
                "last_probe_ok_at": None,
                "models": [
                    entry("beam-contributor", "beam-contributor",
                          ["reflection/beam-contributor:free"]),
                    entry("reflection/beam-contributor:free",
                          "beam-contributor", ["beam-contributor"]),
                ]}]}
        self.assertEqual(audit_catalog(catalog), [])
        catalog["providers_catalog"][0]["models"][0][
            "canonical_siblings"] = []
        problems = audit_catalog(catalog)
        self.assertTrue(any("canonical_siblings" in p for p in problems))

    def test_router_card_stamps_siblings(self):
        card = _router_provider_card({
            "provider_id": "bazaarlink", "claim_url": "",
            "access_section": "truly_free",
            "models": [{"id": "beam-contributor"},
                       {"id": "reflection/beam-contributor:free"},
                       {"id": "auto:free"}]}, {})
        by_id = {m["id"]: m["canonical_siblings"] for m in card["models"]}
        self.assertEqual(by_id["beam-contributor"],
                         ["reflection/beam-contributor:free"])
        self.assertEqual(by_id["auto:free"], [])


if __name__ == "__main__":
    unittest.main()
