"""Feed stated-metadata consistency (live audit 2026-12-23).

A feed record is written once, when the deal is announced; the
catalog entry keeps moving. Live:
nvidia/nemotron-3-ultra-550b-a55b:free published feed
supports_tools=False / summary "tools: no" while provider_models
stated True / "tools: yes" (a probe had flipped tool support after
announcement), and the portal only fills supports_tools when the
key is absent, so the board showed the stale claim. Active routable
deals now mirror the live catalog entry's supports_tools /
context_length at publish time, the generated summary/social clause
is re-synced, and audit_feed hard-rejects the contradicted shape.
Expired deals are history and keep their announcement-time claim;
non-routable deals have no catalog entry to mirror.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import publishers  # noqa: E402

MODEL_ID = "nvidia/nemotron-3-ultra-550b-a55b:free"
ACTIVE = {MODEL_ID: {"id": MODEL_ID, "supports_tools": True,
                     "context_length": 1000000}}


def _persisted(**over):
    deal = {
        "key": "nvidia:nemotron-3-ultra-550b-a55b", "status": "active", "reason": None,
        "category": "llm_api", "source": "openrouter",
        "routable": True, "openrouter_id": MODEL_ID,
        "supports_tools": False, "supports_vision": None, "context_length": 1000000,
        "summary": ("NVIDIA: Nemotron 3 Ultra (free) is now free on "
                    "OpenRouter (1,000,000 ctx, tools: no)."),
        "social_post": (f"FREE on OpenRouter: {MODEL_ID} - 1,000,000 "
                        "context, tool calling not supported. "
                        "https://openrouter.ai/x"),
        "billing": {"offer_type": "free_tier", "requires_card": False,
                    "requires_deposit": False},
        "limits": {"limit_basis": "requests", "rpm": 20, "rpd": 50,
                   "limit_source": "docs"},
    }
    deal.update(over)
    return deal


class TestFeedStatedRepairAndAudit(unittest.TestCase):
    def test_audit_rejects_pre_fix_shape(self):
        problems = publishers.audit_feed(
            [_persisted()], active_models=ACTIVE)
        self.assertEqual(len(problems), 2)
        self.assertTrue(all("nemotron-3-ultra" in p for p in problems))

    def test_repair_heals_persisted_record(self):
        deals = [_persisted()]
        publishers._repair_feed_stated(deals, ACTIVE)
        self.assertIs(deals[0]["supports_tools"], True)
        self.assertIn("tools: yes", deals[0]["summary"])
        self.assertIn("tool calling supported.", deals[0]["social_post"])
        self.assertEqual(
            publishers.audit_feed(deals, active_models=ACTIVE), [])

    def test_repair_syncs_context_change(self):
        deals = [_persisted(context_length=262144,
                            supports_tools=True,
                            summary=("NVIDIA: Nemotron 3 Ultra (free) is "
                                     "now free on OpenRouter (262,144 "
                                     "ctx, tools: yes)."))]
        publishers._repair_feed_stated(deals, ACTIVE)
        self.assertEqual(deals[0]["context_length"], 1000000)
        self.assertIn("1,000,000 ctx", deals[0]["summary"])

    def test_expired_deal_keeps_announcement_claim(self):
        deals = [_persisted(status="expired", reason="repeated_failures")]
        publishers._repair_feed_stated(deals, ACTIVE)
        self.assertIs(deals[0]["supports_tools"], False)
        self.assertEqual(
            publishers.audit_feed(deals, active_models=ACTIVE), [])

    def test_non_routable_and_unknown_model_untouched(self):
        promo = _persisted(key="mistral:mistral-5-0-nano",
                           routable=False, openrouter_id="")
        gone = _persisted(key="google:gemma-4-31b-it",
                          openrouter_id="google/gemma-4-31b-it:free")
        deals = [promo, gone]
        publishers._repair_feed_stated(deals, ACTIVE)
        self.assertIs(promo["supports_tools"], False)
        self.assertIs(gone["supports_tools"], False)
        self.assertEqual(
            publishers.audit_feed(deals, active_models=ACTIVE), [])

    def test_no_active_models_is_noop(self):
        deals = [_persisted()]
        publishers._repair_feed_stated(deals, None)
        self.assertIs(deals[0]["supports_tools"], False)
        self.assertEqual(publishers.audit_feed(deals), [])


if __name__ == "__main__":
    unittest.main()
