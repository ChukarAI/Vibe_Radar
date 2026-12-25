"""Extractor grant deals duplicating the catalog credits deal.

Live audit 2026-12-25: three active APMix cards for one signup
grant — apmix:credits (one-time 5M weighted tokens, ~50M effective
at the model's 0.1x rate, source catalog_credit_offer) beside two
extractor deals apmix:hy4-flash / apmix:hy4.1-flash labelled
deal_type free_tier with grant_tokens_total 50,000,000. The
extractor saw the same grant from posts and published it as a
recurring free tier at 10x the stated weighted size; the
one-active-credit-deal audit only counted catalog_credit_offer
records, so nothing rejected the shape, and the duplicates were
also announcement-eligible.

Fix: drop_credit_grant_duplicates removes such deals before the
feed/announcements, update_feed expires persisted copies as
superseded when the provider's credits deal refreshes, and
audit_feed hard-rejects the shape. A promo claiming no grant and
routable deals are untouched.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import config, publishers


def _credit_deal():
    return {
        "provider": "apmix", "model_id": "", "category": "llm_api",
        "deal_type": "credits", "routable": False, "openrouter_id": "",
        "context_length": 1024000, "supports_tools": True,
        "claim_url": "https://apmix.example/pricing",
        "summary": "One-time credit grant, not a recurring free tier: "
                   "5,000,000 grant tokens per account across 1 "
                   "model(s) (hy4.1-flash-free), live-probed.",
        "social_post": "One-time credits on APMix.",
        "source": "catalog_credit_offer", "added_at": 1798038889,
        "billing": {"offer_type": "free_credits",
                    "requires_card": False, "requires_deposit": False},
        "tiers": [],
        "limits": {"limit_basis": "tokens",
                   "grant_tokens_total": 5000000,
                   "limit_source": "docs",
                   "limit_note": "one-time 5M free weighted tokens"},
    }


def _extractor_deal(model_id="hy4-flash", grant=50000000):
    return {
        "provider": "apmix", "model_id": model_id,
        "category": "llm_api", "deal_type": "free_tier",
        "routable": False, "openrouter_id": "",
        "context_length": 0, "supports_tools": None,
        "claim_url": f"https://apmix.example/models/{model_id}-free",
        "summary": "Apmix offers Hy4 Flash for free with 50M free "
                   "tokens upon signup and no card needed.",
        "social_post": "Hy4 Flash is free on apmix with 50M free "
                       "tokens on signup.",
        "source": "llm",
        "billing": {"offer_type": "free_tier",
                    "requires_card": False, "requires_deposit": False},
        "tiers": [],
        "limits": {"limit_basis": "tokens",
                   "grant_tokens_total": grant,
                   "limit_source": "reported",
                   "limit_note": "50M free tokens when you sign up"},
    }


class TestDropDuplicates(unittest.TestCase):
    def test_extractor_grant_deal_dropped(self):
        kept = publishers.drop_credit_grant_duplicates(
            [_extractor_deal(), _extractor_deal("hy4.1-flash")],
            [_credit_deal()])
        self.assertEqual(kept, [])

    def test_no_grant_promo_kept(self):
        promo = _extractor_deal()
        promo["deal_type"] = "promo"
        promo["limits"] = {"limit_basis": "unknown",
                           "grant_tokens_total": None}
        kept = publishers.drop_credit_grant_duplicates(
            [promo], [_credit_deal()])
        self.assertEqual(kept, [promo])

    def test_other_provider_grant_kept(self):
        deal = _extractor_deal()
        deal["provider"] = "mistral"
        kept = publishers.drop_credit_grant_duplicates(
            [deal], [_credit_deal()])
        self.assertEqual(kept, [deal])

    def test_routable_deal_kept(self):
        deal = _extractor_deal()
        deal["routable"] = True
        deal["openrouter_id"] = "apmix/hy4-flash:free"
        kept = publishers.drop_credit_grant_duplicates(
            [deal], [_credit_deal()])
        self.assertEqual(kept, [deal])

    def test_no_credit_deals_noop(self):
        deals = [_extractor_deal()]
        self.assertEqual(
            publishers.drop_credit_grant_duplicates(deals, []), deals)


class TestPersistedDuplicatesExpire(unittest.TestCase):
    def test_live_shape_heals(self):
        # Persisted live shape: all three records active on disk.
        records = []
        for deal in (_extractor_deal(), _extractor_deal("hy4.1-flash"),
                     _credit_deal()):
            record = publishers._deal_record(copy.deepcopy(deal), {})
            record["status"] = "active"
            record["expired_at"] = None
            record["valid_until"] = None
            records.append(record)
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.json"
            feed_path.write_text(
                json.dumps(
                    {"updated_at": 1798163588, "deals": records,
                     "sponsored": []}),
                encoding="utf-8")
            with mock.patch.object(config, "FEED_PATH", feed_path):
                feed = publishers.update_feed([_credit_deal()], [], {})
        by_key = {d["key"]: d for d in feed["deals"]}
        self.assertEqual(by_key["apmix:credits"]["status"], "active")
        for key in ("apmix:hy4-flash", "apmix:hy4.1-flash"):
            self.assertEqual(by_key[key]["status"], "expired")
            self.assertEqual(by_key[key]["reason"], "superseded")


class TestAuditRejectsShape(unittest.TestCase):
    def test_audit_flags_both_duplicates(self):
        deals = []
        for deal in (_extractor_deal(), _extractor_deal("hy4.1-flash"),
                     _credit_deal()):
            record = publishers._deal_record(copy.deepcopy(deal), {})
            record["status"] = "active"
            deals.append(record)
        problems = publishers.audit_feed(deals, set())
        dup = [p for p in problems if "duplicates the provider" in p]
        self.assertEqual(len(dup), 2)

    def test_audit_clean_after_expiry(self):
        deals = []
        for deal in (_extractor_deal(), _credit_deal()):
            record = publishers._deal_record(copy.deepcopy(deal), {})
            record["status"] = ("expired"
                                if deal["source"] == "llm" else "active")
            deals.append(record)
        problems = publishers.audit_feed(deals, set())
        self.assertEqual(
            [p for p in problems if "duplicates" in p], [])


if __name__ == "__main__":
    unittest.main()
