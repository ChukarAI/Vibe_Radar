"""Credit-offer feed deals must keep their first-seen age.

Live audit 2026-12-24: both active credits deals (byteplus:credits,
apmix:hy4-flash-free) published added_at exactly equal to the
catalog generated_at, i.e. age 0.0h, while every other deal aged
normally. credit_offer_deals re-synthesizes the deal every sweep and
update_feed overwrote the persisted record with _deal_record's
added_at=now, so the portal showed both offers as just added
forever and the feed sort pinned them on top.

Fix: the synthesized deal carries first-seen = earliest granted
model added_at, _deal_record honors it, refreshing an active deal
keeps the earliest added_at (healing a persisted reset value), a
deal returning from expired is genuinely new, and a credit deal
refreshed this sweep never stale-expires however old it is.
"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, publishers  # noqa: E402

AFF = {"url_params": {}, "sponsored": []}
DAY = 86400


def _catalog(added_at):
    return {"providers_catalog": [{
        "provider_id": "byteplus", "name": "BytePlus",
        "access_section": "credits_only",
        "verification_status": "catalog_listed",
        "category": "llm_api", "claim_url": "https://example.com/claim",
        "models": [{
            "id": "m1", "added_at": added_at, "context_length": 262144,
            "supports_tools": None, "billing": {"offer_type": "credits"},
            "tiers": [],
            "limits": {"grant_tokens_total": 500000,
                       "limit_note": "one-time"},
        }],
    }]}


def _persisted_credit(added_at, **over):
    deal = {
        "key": "byteplus:credits", "provider": "byteplus", "model_id": "m1",
        "deal_type": "credits", "routable": False, "openrouter_id": "",
        "claim_url": "https://example.com/claim",
        "direct_url": "https://example.com/claim",
        "has_affiliate": False, "summary": "s", "status": "active",
        "added_at": added_at, "expired_at": None, "valid_until": None,
        "billing": {"offer_type": "credits"}, "tiers": [],
        "limits": {"grant_tokens_total": 500000},
    }
    deal.update(over)
    return deal


class TestFeedCreditAddedAt(unittest.TestCase):
    def _run(self, persisted, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.json"
            feed_path.write_text(json.dumps(
                {"updated_at": 0, "deals": persisted, "sponsored": []}))
            with mock.patch.object(config, "FEED_PATH", feed_path), \
                    mock.patch.object(config, "DOCS_DIR", Path(tmp)):
                feed = publishers.update_feed(
                    publishers.credit_offer_deals(catalog), [], AFF)
            return {d["key"]: d for d in feed["deals"]}

    def test_synthesized_deal_carries_first_seen(self):
        first_seen = int(time.time()) - 3 * DAY
        deals = publishers.credit_offer_deals(_catalog(first_seen))
        self.assertEqual(deals[0]["added_at"], first_seen)

    def test_refresh_heals_reset_added_at(self):
        now = int(time.time())
        first_seen = now - 3 * DAY
        out = self._run([_persisted_credit(now)], _catalog(first_seen))
        self.assertEqual(out["byteplus:credits"]["added_at"], first_seen)
        self.assertEqual(out["byteplus:credits"]["status"], "active")

    def test_refresh_never_resets_age(self):
        now = int(time.time())
        first_seen = now - 3 * DAY
        out = self._run([_persisted_credit(first_seen)],
                        _catalog(first_seen))
        self.assertEqual(out["byteplus:credits"]["added_at"], first_seen)

    def test_old_live_credit_deal_never_stale_expires(self):
        now = int(time.time())
        first_seen = now - 90 * DAY
        out = self._run([_persisted_credit(first_seen)],
                        _catalog(first_seen))
        self.assertEqual(out["byteplus:credits"]["status"], "active")
        self.assertEqual(out["byteplus:credits"]["added_at"], first_seen)

    def test_returning_from_expired_is_new(self):
        now = int(time.time())
        first_seen = now - 90 * DAY
        out = self._run(
            [_persisted_credit(first_seen, status="expired",
                               expired_at=now - DAY, reason="stale_45d")],
            _catalog(first_seen))
        deal = out["byteplus:credits"]
        self.assertEqual(deal["status"], "active")
        self.assertGreaterEqual(deal["added_at"], now - 60)


if __name__ == "__main__":
    unittest.main()
