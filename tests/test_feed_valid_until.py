"""Stated promo end dates expire feed deals (audit 2026-12-22).

Live feed held an active non-routable promo whose own social text said
"up to 99% off ... until Dec 2, 2026" — still active on Dec 22, with
the provider's pricing page back to full price. The only expiry a
non-routable deal had was the 45-day stale rule, so a dead promo
published as active for weeks. The extractor also had no field for a
stated end date, so the information existed only as prose.

Fix: extractor captures valid_until (explicit end date only, strict
null discipline; already-ended deals are dropped at extraction), the
feed record carries it, update_feed backfills it from a persisted
deal's own text and expires active deals past it with
reason=promo_ended, and audit_feed hard-rejects an active deal past
its stated end. A routable model still live in provider_models stays
exempt: its expiry is probe-driven.
"""
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, extractor, publishers  # noqa: E402

AFF = {"url_params": {}, "sponsored": []}
DAY = 86400


def _epoch(year, month, day):
    return int(datetime(year, month, day, 23, 59, 59,
                        tzinfo=timezone.utc).timestamp())


def _persisted(**over):
    now = int(time.time())
    deal = {
        "key": "deepseek:deepseek-v4.1-flash-eco", "provider": "deepseek",
        "model_id": "deepseek-v4.1-flash-eco", "deal_type": "promo",
        "routable": False, "openrouter_id": "",
        "claim_url": "https://router.bynara.id/pricing",
        "direct_url": "https://router.bynara.id/pricing",
        "has_affiliate": False, "summary": "promo",
        "social_post": "DeepSeek promo: up to 99% off API usage paid "
                       "with credits until Dec 2, 2026. "
                       "See https://router.bynara.id/pricing",
        "status": "active", "reason": None, "added_at": now - 3 * DAY, "expired_at": None,
        "category": "llm_api", "context_length": 0,
        "supports_tools": None, "supports_vision": None, "source": "llm",
        "billing": {}, "tiers": [], "limits": {},
    }
    deal.update(over)
    return deal


class TestParseValidUntil(unittest.TestCase):
    def test_iso_date_is_end_of_day(self):
        self.assertEqual(extractor.parse_valid_until("2026-12-02"),
                         _epoch(2026, 12, 2))

    def test_unstated_shapes_are_none(self):
        for value in (None, "", "soon", "Dec 2, 2026", True, 0, -5, 1.5):
            self.assertIsNone(extractor.parse_valid_until(value), value)

    def test_stated_end_in_text(self):
        self.assertEqual(
            extractor.stated_valid_until("99% off until Dec 2, 2026."),
            _epoch(2026, 12, 2))
        self.assertEqual(
            extractor.stated_valid_until("valid through 2027-01-15"),
            _epoch(2027, 1, 15))
        self.assertEqual(
            extractor.stated_valid_until("offer ends 15 January 2027"),
            _epoch(2027, 1, 15))

    def test_bare_date_is_not_an_expiry(self):
        self.assertIsNone(extractor.stated_valid_until(
            "Launched Dec 2, 2026 with free credits"))
        self.assertIsNone(extractor.stated_valid_until("no dates here"))


class TestSanitizeValidUntil(unittest.TestCase):
    def _raw(self, **over):
        raw = {
            "provider": "deepseek", "model_id": "deepseek-v4.1-flash-eco",
            "deal_type": "promo", "routable": False, "openrouter_id": "",
            "claim_url": "https://router.bynara.id/pricing",
            "summary": "99% off promo.",
            "social_post": "99% off https://router.bynara.id/pricing",
        }
        raw.update(over)
        return raw

    def test_future_end_date_kept_structured(self):
        deal = extractor._sanitize_deal(
            self._raw(valid_until="2099-01-15"), "llm")
        self.assertEqual(deal["valid_until"], _epoch(2099, 1, 15))

    def test_already_ended_deal_dropped(self):
        self.assertIsNone(extractor._sanitize_deal(
            self._raw(valid_until="2020-01-15"), "llm"))

    def test_stated_end_in_text_used_and_enforced(self):
        self.assertIsNone(extractor._sanitize_deal(self._raw(
            social_post="99% off until Dec 2, 2020. "
                        "https://router.bynara.id/pricing"), "llm"))

    def test_unstated_is_none(self):
        deal = extractor._sanitize_deal(self._raw(), "llm")
        self.assertIsNone(deal["valid_until"])


class TestFeedPromoEnded(unittest.TestCase):
    def _run(self, deals, active_ids=None):
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.json"
            feed_path.write_text(json.dumps(
                {"updated_at": 0, "deals": deals, "sponsored": []}))
            with mock.patch.object(config, "FEED_PATH", feed_path), \
                    mock.patch.object(config, "DOCS_DIR", Path(tmp)):
                feed = publishers.update_feed(
                    [], [], AFF, active_routable_ids=active_ids or set())
            return {d["key"]: d for d in feed["deals"]}

    def test_persisted_promo_backfilled_and_expired(self):
        # The live shape: no valid_until field, end date only in prose,
        # added 3 days ago so the 45-day stale rule cannot save it.
        out = self._run([_persisted()])
        deal = out["deepseek:deepseek-v4.1-flash-eco"]
        self.assertEqual(deal["valid_until"], _epoch(2026, 12, 2))
        self.assertEqual(deal["status"], "expired")
        self.assertEqual(deal["reason"], "promo_ended")
        self.assertEqual(deal["expired_at"], _epoch(2026, 12, 2))

    def test_future_valid_until_stays_active(self):
        future = int(time.time()) + 10 * DAY
        out = self._run([_persisted(valid_until=future,
                                    social_post="promo")])
        deal = out["deepseek:deepseek-v4.1-flash-eco"]
        self.assertEqual(deal["status"], "active")
        self.assertEqual(deal["valid_until"], future)

    def test_unstated_valid_until_backfilled_null(self):
        out = self._run([_persisted(social_post="promo, no end stated")])
        deal = out["deepseek:deepseek-v4.1-flash-eco"]
        self.assertIsNone(deal["valid_until"])
        self.assertEqual(deal["status"], "active")

    def test_live_routable_exempt(self):
        past = int(time.time()) - DAY
        out = self._run([_persisted(
            key="google:gemma-4-31b-it", provider="google",
            model_id="gemma-4-31b-it", deal_type="free_tier",
            routable=True, openrouter_id="google/gemma-4-31b-it:free",
            valid_until=past, social_post="free",
            billing={"offer_type": "free_tier", "requires_card": False,
                     "requires_deposit": False},
            limits=dict(config.OPENROUTER_FREE_LIMITS))],
            active_ids={"google/gemma-4-31b-it:free"})
        self.assertEqual(out["google:gemma-4-31b-it"]["status"], "active")

    def test_audit_rejects_active_past_valid_until(self):
        now = int(time.time())
        problems = publishers.audit_feed(
            [_persisted(valid_until=now - DAY)], set(), now=now)
        self.assertEqual(len(problems), 1)
        self.assertIn("valid_until", problems[0])

    def test_audit_rejects_bad_valid_until_type(self):
        problems = publishers.audit_feed(
            [_persisted(valid_until="2026-12-02")], set())
        self.assertEqual(len(problems), 1)

    def test_new_deal_record_carries_valid_until(self):
        future = int(time.time()) + 10 * DAY
        record = publishers._deal_record({
            "provider": "deepseek", "model_id": "m", "deal_type": "promo",
            "routable": False, "openrouter_id": "",
            "claim_url": "https://router.bynara.id/pricing",
            "summary": "s", "social_post": "s", "source": "llm",
            "valid_until": future,
        }, AFF)
        self.assertEqual(record["valid_until"], future)


if __name__ == "__main__":
    unittest.main()
