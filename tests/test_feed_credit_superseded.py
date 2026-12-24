"""Credit-offer deal identity + grant-scope honesty (2026-12-24).

Live audit: APMix published two active credit deals for one grant —
apmix:hy4-flash-free ("5,000,000 grant tokens across 1 model(s)")
beside apmix:credits ("5,000,000 grant tokens per model across
2 model(s)"). The deal key flipped when a second granted model
appeared (model_id stamped only for a sole granted model), the old
record never expired, and "per model" was inferred from the model
count although APMix's stated grant is per new account, shared.
The deal is provider-level: model_id stays empty (key always
"<provider>:credits"), a superseded record expires in update_feed,
audit_feed hard-rejects two active credit deals per provider, and
grant scope is claimed only when every granted model's limit_note
states it.
"""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import config, publishers


def _model(mid, grant, note):
    return {
        "id": mid, "context_length": 1024000, "supports_tools": True,
        "added_at": 1798038889,
        "billing": {"offer_type": "free_credits", "requires_card": False,
                    "requires_deposit": False},
        "limits": {"limit_basis": "tokens", "grant_tokens_total": grant,
                   "limit_source": "docs", "limit_note": note},
        "tiers": [],
    }


def _catalog(models):
    return {"providers_catalog": [{
        "provider_id": "apmix", "name": "APMix",
        "claim_url": "https://apmix.example/pricing",
        "access_section": "credits_only",
        "verification_status": "live_probed", "models": models,
    }]}


ACCOUNT_NOTE = ("one-time 5M free weighted tokens per new account, "
                "no expiry, no card; no recurring free tier")
ONE = _catalog([_model("hy4-flash-free", 5000000, ACCOUNT_NOTE)])
TWO = _catalog([_model("hy4-flash-free", 5000000, ACCOUNT_NOTE),
                _model("hy4.1-flash-free", 5000000, ACCOUNT_NOTE)])


class TestStableKeyAndScope(unittest.TestCase):
    def test_key_stable_across_granted_count(self):
        for catalog in (ONE, TWO):
            deal = publishers.credit_offer_deals(copy.deepcopy(catalog))[0]
            self.assertEqual(deal["model_id"], "")
            record = publishers._deal_record(copy.deepcopy(deal), {})
            self.assertEqual(record["key"], "apmix:credits")

    def test_account_grant_never_claims_per_model(self):
        deal = publishers.credit_offer_deals(copy.deepcopy(TWO))[0]
        self.assertIn("5,000,000 grant tokens per account", deal["summary"])
        self.assertNotIn("per model", deal["summary"])
        self.assertNotIn("per model", deal["social_post"])

    def test_per_model_only_when_stated(self):
        catalog = _catalog([
            _model("a", 500000, "one-time quota per model"),
            _model("b", 500000, "one-time quota per model"),
        ])
        deal = publishers.credit_offer_deals(catalog)[0]
        self.assertIn("500,000 grant tokens per model", deal["summary"])

    def test_unstated_scope_claims_nothing(self):
        catalog = _catalog([_model("a", 500000, "one-time grant"),
                            _model("b", 500000, "one-time grant")])
        deal = publishers.credit_offer_deals(catalog)[0]
        self.assertIn("500,000 grant tokens across", deal["summary"])


class TestSupersededRecordExpires(unittest.TestCase):
    def test_legacy_single_model_record_expires(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.json"
            with mock.patch.object(config, "FEED_PATH", feed_path):
                # Legacy shape: sole granted model stamped into the key.
                legacy = publishers.credit_offer_deals(
                    copy.deepcopy(ONE))[0]
                legacy["model_id"] = "hy4-flash-free"
                feed = publishers.update_feed([legacy], [], {})
                self.assertEqual(
                    [(d["key"], d["status"]) for d in feed["deals"]],
                    [("apmix:hy4-flash-free", "active")])
                # Next sweep: second granted model, provider-level key.
                feed = publishers.update_feed(
                    publishers.credit_offer_deals(copy.deepcopy(TWO)),
                    [], {})
        by_key = {d["key"]: d for d in feed["deals"]}
        self.assertEqual(by_key["apmix:credits"]["status"], "active")
        self.assertEqual(by_key["apmix:hy4-flash-free"]["status"],
                         "expired")
        self.assertEqual(by_key["apmix:hy4-flash-free"]["reason"],
                         "superseded")

    def test_audit_rejects_two_active_credit_deals(self):
        deals = [
            {"key": "apmix:hy4-flash-free", "provider": "apmix",
             "source": "catalog_credit_offer", "status": "active"},
            {"key": "apmix:credits", "provider": "apmix",
             "source": "catalog_credit_offer", "status": "active"},
        ]
        problems = publishers.audit_feed(deals, set())
        self.assertTrue(any("second active credit-offer" in p
                            for p in problems))


if __name__ == "__main__":
    unittest.main()
