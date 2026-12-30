"""OpenRouter stated billing (live audit 2026-12-22).

All 10 OpenRouter models published billing requires_card=null /
requires_deposit=null in every section (provider_models,
providers_catalog, feed deals) while every other truly_free provider
stated false/false. The docs state the Free plan needs no card and
:free models need no credit purchase (buying credits only raises
the daily cap), so the null was not an honest unknown: the portal's
NO CARD / NO DEPOSIT filters (=== false) dropped the flagship
truly_free provider and its cards showed no badge. OpenRouter
billing is now stated from config.OPENROUTER_FREE_BILLING at deal
record creation, catalog entry creation, metadata refresh and
publish time (persisted records repaired), and audit_catalog /
audit_feed hard-reject the null shape. Non-OpenRouter providers keep
their own stated billing, honest nulls included.
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers  # noqa: E402
from src.main import _refresh_metadata  # noqa: E402
from src.verifier import _entry_from_deal  # noqa: E402

AFF = {"url_params": {}, "sponsored": []}
NULL_BILLING = {"offer_type": "free_tier", "requires_card": None,
                "requires_deposit": None, "deposit_amount_usd": None,
                "discount_percent": None, "promo_code": None}


def _deal(**over):
    deal = {
        "provider": "google", "model_id": "gemma-4-31b-it",
        "deal_type": "free_tier", "routable": True,
        "openrouter_id": "google/gemma-4-31b-it:free",
        "claim_url": "https://openrouter.ai/google/gemma-4-31b-it:free",
        "summary": "s", "social_post": "s", "source": "openrouter",
        "context_length": 262144, "supports_tools": True,
        "supports_vision": None, "billing": dict(NULL_BILLING),
    }
    deal.update(over)
    return deal


class TestStatedBilling(unittest.TestCase):
    def test_deal_record_states_no_card_no_deposit(self):
        record = publishers._deal_record(_deal(), AFF)
        self.assertIs(record["billing"]["requires_card"], False)
        self.assertIs(record["billing"]["requires_deposit"], False)
        self.assertEqual(record["billing"]["offer_type"], "free_tier")

    def test_non_routable_deal_keeps_own_billing(self):
        record = publishers._deal_record(_deal(
            routable=False, openrouter_id="",
            billing={"offer_type": "free_tier",
                     "requires_card": None,
                     "requires_deposit": None}), AFF)
        self.assertIsNone(record["billing"]["requires_card"])
        self.assertIsNone(record["billing"]["requires_deposit"])

    def test_catalog_entry_states_billing(self):
        entry = _entry_from_deal(_deal(_probe_outcome="ok",
                                       _probe_latency_ms=100))
        self.assertIs(entry["billing"]["requires_card"], False)
        self.assertIs(entry["billing"]["requires_deposit"], False)

    def test_refresh_heals_persisted_entry(self):
        catalog = {"provider_models": [{
            "id": "google/gemma-4-31b-it:free",
            "billing": dict(NULL_BILLING), "limits": {}}]}
        _refresh_metadata(catalog, [])
        billing = catalog["provider_models"][0]["billing"]
        self.assertIs(billing["requires_card"], False)
        self.assertIs(billing["requires_deposit"], False)

    def test_model_billing_scoped_to_openrouter(self):
        self.assertIs(publishers._model_billing(
            "openrouter", NULL_BILLING)["requires_card"], False)
        other = publishers._model_billing("cline", NULL_BILLING)
        self.assertIsNone(other["requires_card"])


class TestFeedRepairAndAudit(unittest.TestCase):
    def _persisted(self, **over):
        deal = {
            "key": "google:gemma-4-31b-it", "status": "active", "reason": None,
            "category": "llm_api", "context_length": 262144, "supports_tools": True, "supports_vision": None, "source": "openrouter", "social_post": "s", 
            "routable": True,
            "openrouter_id": "google/gemma-4-31b-it:free",
            "billing": dict(NULL_BILLING),
            "limits": {"limit_basis": "requests", "rpm": 20,
                       "rpd": 50, "limit_source": "docs"},
        }
        deal.update(over)
        return deal

    def test_audit_rejects_pre_fix_shape(self):
        problems = publishers.audit_feed([self._persisted()])
        self.assertEqual(len(problems), 1)
        self.assertIn("google:gemma-4-31b-it", problems[0])

    def test_repair_heals_persisted_record(self):
        deals = [self._persisted()]
        publishers._repair_feed_billing(deals)
        self.assertEqual(publishers.audit_feed(deals), [])
        self.assertIs(deals[0]["billing"]["requires_card"], False)

    def test_non_routable_untouched_and_unflagged(self):
        promo = {"key": "mistral:mistral-5-0-nano", "status": "active", "reason": None,
                 "category": "llm_api", "context_length": 0,
                 "supports_tools": None, "supports_vision": None, "source": "llm",
                 "social_post": "s",
                 "routable": False, "openrouter_id": "",
                 "billing": dict(NULL_BILLING),
                 "limits": {"limit_basis": "tokens", "rpm": None,
                            "rpd": None}}
        deals = [promo]
        publishers._repair_feed_billing(deals)
        self.assertEqual(publishers.audit_feed(deals), [])
        self.assertIsNone(deals[0]["billing"]["requires_card"])


class TestCatalogAudit(unittest.TestCase):
    def _catalog(self, billing):
        model = {
            "id": "google/gemma-4-31b-it:free",
            "canonical_id": "gemma-4-31b-it", "is_alias": False,
            "canonical_siblings": [], "context_length": 262144,
            "supports_tools": True, "supports_vision": None,
            "upstream_listed": None, "role_hint": "chat",
            "category": "llm_api", "billing": billing, "tiers": [],
            "limits": {"limit_basis": "requests", "rpm": 20,
                       "rpd": 50},
            "identity": "verified", "identity_checked_at": 1,
            "identity_attempted_at": None, "identity_notes": None,
            "added_at": 1, "last_verified": 1, "latency_ms": 100,
            "latency_measured_at": 1, "latency_samples": [100],
            "probe_ok": 1, "probe_total": 1, "samples": 1,
            "success_rate": 1.0, "latency_p50_ms": 100,
            "last_probe_at": 1, "last_probe_outcome": "ok",
            "free": True, "price_micros": 0, "tier": None,
            "quality_score": None, "quality_source": None,
            "coding_rating": None, "coding_source": None,
            "webdev_rating": None, "webdev_source": None,
            "summary": "s (262,144 ctx, tools: yes).",
        }
        return {
            "provider_models": [copy.deepcopy(model)],
            "keyless_endpoints": [],
            "providers": [{"id": "openrouter",
                           "base_url": "https://openrouter.ai/api/v1",
                           "models": [{"id": model["id"],
                                       "context": 262144,
                                       "supports_tools": True,
                                       "role_hint": "chat"}]}],
            "daily_free_chain": [f"openrouter/{model['id']}"],
            "providers_catalog": [{
                "provider_id": "openrouter", "name": "OpenRouter",
                "base_url": "https://openrouter.ai/api/v1",
                "access_section": "truly_free", "requires_key": True,
                "verification_status": "live_probed",
                "last_discovery_at": 1, "last_probe_at": 1,
                "last_probe_outcome": "ok", "last_probe_ok_at": 1,
                "models": [copy.deepcopy(model)],
            }],
            "infra_catalog": [],
        }

    def test_audit_rejects_null_billing_both_sections(self):
        problems = publishers.audit_catalog(
            self._catalog(dict(NULL_BILLING)))
        billing_problems = [p for p in problems
                            if "docs no-card" in p]
        self.assertEqual(len(billing_problems), 2, problems)

    def test_audit_accepts_stated_billing(self):
        stated = publishers.normalize_billing(
            config.OPENROUTER_FREE_BILLING)
        problems = publishers.audit_catalog(self._catalog(stated))
        self.assertEqual(
            [p for p in problems if "docs no-card" in p], [])


if __name__ == "__main__":
    unittest.main()
