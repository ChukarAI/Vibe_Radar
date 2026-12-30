"""Feed credits-deal stated honesty (live audit 2026-12-23 evening).

The provider-level one-time-credit deal copied granted[0]'s
context_length / supports_tools. Live: BytePlus published
supports_tools=False while all 17 granted models state null, and
context_length=1048576 while 5 of the 17 state 262144. A
provider-level deal now claims a context/tools value only when
every granted model states the same one (mixed or unstated
publishes 0 / null), _deal_record no longer coerces unstated tools
to False, the Telegram card makes no tools claim for null, and
audit_feed hard-rejects a persisted active credits deal that
disagrees with the synthesized uniform values.
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import publishers  # noqa: E402


def _model(mid, grant, context, tools):
    return {
        "id": mid, "context_length": context, "supports_tools": tools,
        "billing": {"offer_type": "free_credits",
                    "requires_card": None, "requires_deposit": None},
        "limits": {"limit_basis": "tokens",
                   "grant_tokens_total": grant,
                   "limit_source": "docs", "limit_note": "one-time"},
        "tiers": [],
    }


def _catalog(models, pid="byteplus"):
    return {"providers_catalog": [{
        "provider_id": pid, "name": pid.title(),
        "claim_url": f"https://{pid}.example/pricing",
        "category": "llm_api", "access_section": "credits_only",
        "verification_status": "catalog_listed", "models": models,
    }]}


BYTEPLUS_LIKE = _catalog(
    [_model(f"m{i}", 500000, 1048576, None) for i in range(12)]
    + [_model(f"s{i}", 500000, 262144, None) for i in range(5)])


class TestCreditDealStatedHonesty(unittest.TestCase):
    def test_mixed_context_unstated_tools_claim_nothing(self):
        deals = publishers.credit_offer_deals(
            copy.deepcopy(BYTEPLUS_LIKE))
        self.assertEqual(len(deals), 1)
        self.assertEqual(deals[0]["context_length"], 0)
        self.assertIsNone(deals[0]["supports_tools"])

    def test_uniform_stated_values_are_claimed(self):
        catalog = _catalog(
            [_model("hy4-flash-free", 5000000, 1024000, True)],
            pid="apmix")
        deal = publishers.credit_offer_deals(catalog)[0]
        self.assertEqual(deal["context_length"], 1024000)
        self.assertIs(deal["supports_tools"], True)

    def test_uniform_false_tools_is_a_real_claim(self):
        catalog = _catalog([
            _model("a", 100, 262144, False),
            _model("b", 100, 262144, False)])
        deal = publishers.credit_offer_deals(catalog)[0]
        self.assertEqual(deal["context_length"], 262144)
        self.assertIs(deal["supports_tools"], False)

    def test_deal_record_preserves_unstated_tools(self):
        deal = publishers.credit_offer_deals(
            copy.deepcopy(BYTEPLUS_LIKE))[0]
        record = publishers._deal_record(deal, {})
        self.assertIsNone(record["supports_tools"])
        self.assertEqual(record["context_length"], 0)

    def test_audit_rejects_copied_first_model_claim(self):
        synthesized = publishers.credit_offer_deals(
            copy.deepcopy(BYTEPLUS_LIKE))[0]
        persisted = {
            "key": "byteplus:credits", "status": "active", "reason": None,
            "category": "llm_api", "source": "catalog_credit_offer",
            "social_post": "s",
            "routable": False, "openrouter_id": "",
            "supports_tools": False, "supports_vision": None, "context_length": 1048576,
            "limits": {"limit_basis": "tokens",
                       "grant_tokens_total": 500000,
                       "limit_source": "docs"},
        }
        problems = publishers.audit_feed(
            [persisted],
            active_credit_deals={"byteplus:credits": synthesized})
        self.assertEqual(len(problems), 2)
        healed = dict(persisted, supports_tools=None, context_length=0)
        self.assertEqual(publishers.audit_feed(
            [healed],
            active_credit_deals={"byteplus:credits": synthesized}), [])

    def test_audit_rejects_non_bool_tools_and_bad_context(self):
        deal = {"key": "x:y", "status": "active", "reason": None, "routable": False,
                "category": "llm_api", "source": "llm",
                "social_post": "s",
                "openrouter_id": "", "supports_tools": "yes", "supports_vision": None,
                "context_length": -1, "limits": {}}
        self.assertEqual(len(publishers.audit_feed([deal])), 2)

    def test_telegram_card_makes_no_tools_claim_for_null(self):
        card = publishers._telegram_card({
            "deal_type": "free_tier", "provider": "x",
            "model_id": "y", "summary": "s", "routable": True,
            "openrouter_id": "x/y:free", "context_length": 262144,
            "supports_tools": None, "billing": {}, "tiers": [],
            "limits": {}, "claim_url": "https://x.example"})
        self.assertNotIn("tools:", card)
        self.assertIn("ctx 262,144", card)


if __name__ == "__main__":
    unittest.main()
