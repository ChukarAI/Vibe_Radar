"""Feed/catalog limits consistency (live audit 2026-12-22).

Every active routable feed deal published limit_basis=unknown with
rpm/rpd null, while its catalog entry stated the docs-verified
OpenRouter :free limits (20 RPM / 50 RPD); expired routable deals,
built from catalog entries, stated 20/50. The feed contradicted the
catalog and itself, and the portal (which only fills limits when the
key is absent) showed no limits for active deals. Routable deals now
take the same docs limits as the catalog entry at record creation,
persisted records are repaired at publish time, and audit_feed
hard-rejects the contradicted shape. Non-routable promo deals keep
their own reported limits.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers  # noqa: E402

AFF = {"url_params": {}, "sponsored": []}


def _deal(**over):
    deal = {
        "provider": "google", "model_id": "gemma-4-31b-it",
        "deal_type": "free_tier", "routable": True,
        "openrouter_id": "google/gemma-4-31b-it:free",
        "claim_url": "https://openrouter.ai/google/gemma-4-31b-it:free",
        "summary": "s", "social_post": "s", "source": "openrouter",
        "context_length": 262144, "supports_tools": True,
        "supports_vision": None,
    }
    deal.update(over)
    return deal


class TestDealRecordLimits(unittest.TestCase):
    def test_routable_deal_gets_catalog_docs_limits(self):
        record = publishers._deal_record(_deal(), AFF)
        self.assertEqual(record["limits"]["rpm"],
                         config.OPENROUTER_FREE_LIMITS["rpm"])
        self.assertEqual(record["limits"]["rpd"],
                         config.OPENROUTER_FREE_LIMITS["rpd"])
        self.assertEqual(record["limits"]["limit_basis"], "requests")
        self.assertEqual(record["limits"]["limit_source"], "docs")

    def test_routable_deal_measured_fills_gaps_only(self):
        record = publishers._deal_record(
            _deal(measured_limits={"tpm": 12345, "rpm": 999,
                                   "limit_source": "measured"}), AFF)
        # Docs rpm stays authoritative; measured tpm fills the gap.
        self.assertEqual(record["limits"]["rpm"],
                         config.OPENROUTER_FREE_LIMITS["rpm"])
        self.assertEqual(record["limits"]["tpm"], 12345)

    def test_non_routable_deal_keeps_own_limits(self):
        record = publishers._deal_record(_deal(
            routable=False, openrouter_id="",
            limits={"limit_basis": "tokens",
                    "grant_tokens_total": 150_000_000,
                    "limit_source": "reported"}), AFF)
        self.assertEqual(record["limits"]["grant_tokens_total"],
                         150_000_000)
        self.assertIsNone(record["limits"]["rpm"])


class TestFeedRepairAndAudit(unittest.TestCase):
    def _persisted(self, **over):
        deal = {
            "key": "google:gemma-4-31b-it", "status": "active", "reason": None,
            "category": "llm_api", "context_length": 262144, "supports_tools": True, "supports_vision": None, "source": "openrouter", "social_post": "s", 
            "routable": True,
            "openrouter_id": "google/gemma-4-31b-it:free",
            "billing": {"offer_type": "free_tier",
                        "requires_card": False,
                        "requires_deposit": False},
            "limits": {"limit_basis": "unknown", "rpm": None,
                       "rpd": None, "limit_source": None},
        }
        deal.update(over)
        return deal

    def test_audit_rejects_pre_fix_shape(self):
        problems = publishers.audit_feed([self._persisted()])
        self.assertEqual(len(problems), 1)
        self.assertIn("google:gemma-4-31b-it", problems[0])

    def test_repair_heals_persisted_record(self):
        deals = [self._persisted()]
        publishers._repair_feed_limits(deals)
        self.assertEqual(publishers.audit_feed(deals), [])
        self.assertEqual(deals[0]["limits"]["rpm"], 20)
        self.assertEqual(deals[0]["limits"]["rpd"], 50)

    def test_repair_preserves_measured_gap_fields(self):
        deals = [self._persisted(limits={
            "limit_basis": "unknown", "rpm": None, "rpd": None,
            "tpm": 777, "limit_source": "measured"})]
        publishers._repair_feed_limits(deals)
        self.assertEqual(deals[0]["limits"]["tpm"], 777)
        self.assertEqual(deals[0]["limits"]["rpm"], 20)

    def test_non_routable_untouched_and_unflagged(self):
        promo = {"key": "mistral:mistral-5-0-nano", "status": "active", "reason": None,
                 "category": "llm_api", "context_length": 0,
                 "supports_tools": None, "supports_vision": None, "source": "llm",
                 "social_post": "s",
                 "routable": False, "openrouter_id": "",
                 "limits": {"limit_basis": "tokens", "rpm": None,
                            "rpd": None,
                            "grant_tokens_total": 150_000_000}}
        deals = [promo]
        publishers._repair_feed_limits(deals)
        self.assertEqual(publishers.audit_feed(deals), [])
        self.assertIsNone(deals[0]["limits"]["rpm"])


if __name__ == "__main__":
    unittest.main()
