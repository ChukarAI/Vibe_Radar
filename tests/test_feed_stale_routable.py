"""Feed stale-expiry must not kill a live routable model (audit 2026-12-22).

update_feed only receives NEW deals plus probe-expired entries; a
routable model carried in provider_models is never re-announced, so
its feed deal's added_at never refreshes. The 45-day stale rule
therefore expired a still-live routable deal 45 days after it was
first announced (first live hits would land mid-Jan 2027: catalog
models added 2026-12-01), and the portal does not resurrect an
expired feed entry from the catalog, so a live chain model would
show as expired. Live feed at audit: 5 active routable deals for 11
provider_models, the other 6 never announced (baseline).

Fix: main passes the ids still live in provider_models; those deals
never stale-expire (their expiry is probe-driven via expired
entries), a deal already stale-expired while its model stayed live
is repaired back to active, and the 45-day rule still applies to
non-routable promo deals and to routable deals whose model has left
the catalog without an expired entry.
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


def _persisted(**over):
    now = int(time.time())
    deal = {
        "key": "google:gemma-4-31b-it", "provider": "google",
        "model_id": "gemma-4-31b-it", "deal_type": "free_tier",
        "routable": True,
        "openrouter_id": "google/gemma-4-31b-it:free",
        "claim_url": "https://openrouter.ai/google/gemma-4-31b-it:free",
        "direct_url": "https://openrouter.ai/google/gemma-4-31b-it:free",
        "has_affiliate": False, "summary": "s", "status": "active",
        "added_at": now - 60 * DAY, "expired_at": None,
        "billing": {"offer_type": "free_tier", "requires_card": False,
                    "requires_deposit": False},
        "tiers": [],
        "limits": dict(config.OPENROUTER_FREE_LIMITS),
    }
    deal.update(over)
    return deal


class TestFeedStaleRoutable(unittest.TestCase):
    def _run(self, deals, active_ids):
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.json"
            feed_path.write_text(json.dumps(
                {"updated_at": 0, "deals": deals, "sponsored": []}))
            with mock.patch.object(config, "FEED_PATH", feed_path), \
                    mock.patch.object(config, "DOCS_DIR", Path(tmp)):
                feed = publishers.update_feed(
                    [], [], AFF, active_routable_ids=active_ids)
            return {d["key"]: d for d in feed["deals"]}

    def test_live_routable_deal_never_stale_expires(self):
        out = self._run([_persisted()],
                        {"google/gemma-4-31b-it:free"})
        deal = out["google:gemma-4-31b-it"]
        self.assertEqual(deal["status"], "active")
        self.assertIsNone(deal["expired_at"])

    def test_stale_expired_live_deal_is_repaired(self):
        now = int(time.time())
        out = self._run(
            [_persisted(status="expired", expired_at=now - DAY,
                        reason="stale_45d")],
            {"google/gemma-4-31b-it:free"})
        deal = out["google:gemma-4-31b-it"]
        self.assertEqual(deal["status"], "active")
        self.assertIsNone(deal["expired_at"])
        # reason key present on every deal, null while active.
        self.assertIsNone(deal["reason"])

    def test_probe_expired_live_deal_not_resurrected(self):
        # Only the stale rule is repaired; a probe-driven expiry for a
        # model still listed (strike churn) keeps its expired status
        # until a fresh verified deal re-announces it.
        now = int(time.time())
        out = self._run(
            [_persisted(status="expired", expired_at=now - DAY,
                        reason="dead")],
            {"google/gemma-4-31b-it:free"})
        self.assertEqual(out["google:gemma-4-31b-it"]["status"],
                         "expired")

    def test_vanished_routable_deal_still_stale_expires(self):
        out = self._run([_persisted()], set())
        deal = out["google:gemma-4-31b-it"]
        self.assertEqual(deal["status"], "expired")
        self.assertEqual(deal["reason"], "stale_45d")

    def test_non_routable_promo_still_stale_expires(self):
        out = self._run(
            [_persisted(key="mistral:mistral-5-0-nano",
                        provider="mistral",
                        model_id="mistral-5-0-nano",
                        routable=False, openrouter_id="")],
            {"google/gemma-4-31b-it:free"})
        deal = out["mistral:mistral-5-0-nano"]
        self.assertEqual(deal["status"], "expired")
        self.assertEqual(deal["reason"], "stale_45d")

    def test_fresh_deal_untouched(self):
        now = int(time.time())
        out = self._run([_persisted(added_at=now - DAY)], set())
        self.assertEqual(out["google:gemma-4-31b-it"]["status"],
                         "active")


if __name__ == "__main__":
    unittest.main()
