"""One-time-credit providers surface in Router offers, feed.json and
announcement channels (owner decision 2026-12-23, APMix trigger)."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import config, publishers


def _provider(pid, section, models, status="live_probed"):
    return {
        "provider_id": pid, "name": pid.title(),
        "base_url": f"https://api.{pid}.example/v1",
        "claim_url": f"https://{pid}.example/pricing",
        "requires_key": True, "trust_tier": "B",
        "access_section": section, "verification_status": status,
        "models": models,
    }


def _model(mid, grant=None, note=None):
    return {
        "id": mid, "context_length": 1024000, "supports_tools": True,
        "supports_vision": None, "added_at": 1798038889,
        "billing": {"offer_type": "free_credits", "requires_card": False,
                    "requires_deposit": False},
        "limits": {"limit_basis": "tokens", "grant_tokens_total": grant,
                   "limit_source": "docs" if grant else None,
                   "limit_note": note},
        "tiers": [],
    }


CATALOG = {"providers_catalog": [
    _provider("apmix", "credits_only",
              [_model("hy4-flash-free", 5000000,
                      "one-time 5M free weighted tokens, no expiry, no card")]),
    _provider("byteplus", "credits_only",
              [_model(f"m{i}", 500000,
                      "one-time free inference quota per model")
              for i in range(17)],
              status="catalog_listed"),
    _provider("cline", "credits_only", [_model("x:free")],
              status="catalog_listed"),
    _provider("dahl", "credits_only", []),
    _provider("groq", "truly_free", [_model("llama")]),
]}


class CreditOfferDealsTest(unittest.TestCase):
    def test_provider_level_grant_deals_only(self):
        deals = publishers.credit_offer_deals(copy.deepcopy(CATALOG))
        self.assertEqual([d["provider"] for d in deals],
                         ["apmix", "byteplus"])
        apmix, byteplus = deals
        self.assertEqual(apmix["deal_type"], "credits")
        self.assertIn("One-time credit grant", apmix["summary"])
        self.assertIn("not a recurring free tier", apmix["summary"])
        self.assertIn("5,000,000 grant tokens", apmix["summary"])
        self.assertIn("live-probed", apmix["summary"])
        self.assertIn("500,000 grant tokens per model", byteplus["summary"])
        self.assertIn("17 model(s)", byteplus["summary"])
        self.assertIn("catalog-listed, not yet live-probed",
                      byteplus["summary"])

    def test_announcement_dedupe_by_signature(self):
        state = {}
        fresh = publishers.new_credit_offer_deals(
            copy.deepcopy(CATALOG), state)
        self.assertEqual(len(fresh), 2)
        self.assertEqual(
            publishers.new_credit_offer_deals(copy.deepcopy(CATALOG), state),
            [])
        grown = copy.deepcopy(CATALOG)
        grown["providers_catalog"][0]["models"].append(
            _model("hy4-pro-free", 5000000))
        fresh = publishers.new_credit_offer_deals(grown, state)
        self.assertEqual([d["provider"] for d in fresh], ["apmix"])

    def test_channel_texts_label_one_time_with_grant_and_claim(self):
        deal = publishers.credit_offer_deals(copy.deepcopy(CATALOG))[0]
        record = publishers._deal_record(copy.deepcopy(deal), {})
        self.assertIn("[ONE-TIME CREDITS] apmix",
                      publishers._telegram_card(record))
        self.assertIn("5000000 grant tokens (one-time)",
                      publishers._telegram_card(record))
        embed = publishers._discord_embed(record)
        self.assertIn("[ONE-TIME CREDITS]", embed["title"])
        self.assertIn("one-time", embed["description"].lower())
        x = publishers._x_texts([copy.deepcopy(deal)], {})[0]
        self.assertIn("One-time credits", x)
        self.assertIn("not a recurring free tier", x)
        self.assertIn("https://apmix.example/pricing", x)
        bsky = publishers._bluesky_texts([copy.deepcopy(deal)], {})[0]
        self.assertIn("[ONE-TIME CREDITS]", bsky)

    def test_feed_includes_credit_deals(self):
        deals = publishers.credit_offer_deals(copy.deepcopy(CATALOG))
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.json"
            with mock.patch.object(config, "FEED_PATH", feed_path):
                feed = publishers.update_feed(deals, [], {})
                # Second sweep refreshes, never duplicates.
                feed = publishers.update_feed(
                    publishers.credit_offer_deals(copy.deepcopy(CATALOG)),
                    [], {})
        keys = [d["key"] for d in feed["deals"]]
        self.assertEqual(sorted(keys),
                         ["apmix:credits", "byteplus:credits"])
        for deal in feed["deals"]:
            self.assertEqual(deal["status"], "active")
            self.assertEqual(deal["deal_type"], "credits")
            self.assertGreater(deal["limits"]["grant_tokens_total"], 0)


class RouterOffersTest(unittest.TestCase):
    def test_credits_only_in_offers_with_grant_intact(self):
        feed = publishers.build_router_feed(copy.deepcopy(CATALOG), {})
        offers = {c["provider_id"]: c for c in feed["sections"]["offers"]}
        self.assertEqual(sorted(offers), ["apmix", "byteplus", "cline"])
        apmix = offers["apmix"]
        self.assertEqual(apmix["access_section"], "credits_only")
        self.assertEqual(apmix["verification_status"], "live_probed")
        self.assertEqual(apmix["claim_url"], "https://apmix.example/pricing")
        model = apmix["models"][0]
        self.assertEqual(model["limits"]["grant_tokens_total"], 5000000)
        self.assertIn("one-time", model["limits"]["limit_note"])
        self.assertEqual(model["billing"]["offer_type"], "free_credits")
        self.assertIs(model["free"], False)
        self.assertIsNone(model["price_micros"])
        self.assertEqual(model["added_at"], 1798038889)
        self.assertEqual(publishers.audit_router_feed(feed, CATALOG), [])

    def test_audit_catches_stripped_grant_and_missing_offer(self):
        feed = publishers.build_router_feed(copy.deepcopy(CATALOG), {})
        stripped = copy.deepcopy(feed)
        for card in stripped["sections"]["offers"]:
            if card["provider_id"] == "apmix":
                card["models"][0]["limits"]["grant_tokens_total"] = None
        problems = publishers.audit_router_feed(stripped, CATALOG)
        self.assertTrue(any("grant_tokens_total stripped" in p
                            for p in problems), problems)
        missing = copy.deepcopy(feed)
        missing["sections"]["offers"] = [
            c for c in missing["sections"]["offers"]
            if c["provider_id"] != "byteplus"]
        problems = publishers.audit_router_feed(missing, CATALOG)
        self.assertTrue(any("offers missing byteplus" in p
                            for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
