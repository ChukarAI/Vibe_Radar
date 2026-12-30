"""Vision visibility end to end (2026-12-25).

Live audit: supports_vision is stated on 120 of 188 catalog models
(55 true), yet it reached no consumer surface beyond the catalog
JSON itself -- feed deals carried no supports_vision field at all
(the active google/gemma-4-26b-a4b-it deal's model states vision
True in provider_models), the portal rendered no VISION badge on
any model row or deal card, and there was no vision quick filter
beside the TOOLS chip. Vision now mirrors supports_tools through
the feed (deal record, credits uniform claim, active-routable
mirror, legacy repair, audit) and renders only when stated true.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from src import extractor, publishers

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
INDEX = (ROOT / "docs" / "index.html").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())
FEED = json.loads((ROOT / "docs" / "feed.json").read_text())


def _deal(**over):
    deal = {
        "key": "google:gemma-4-26b-a4b-it", "status": "active", "reason": None,
        "category": "llm_api", "context_length": 262144,
        "supports_tools": True, "supports_vision": None,
        "source": "openrouter", "social_post": "s",
        "routable": True,
        "openrouter_id": "google/gemma-4-26b-a4b-it:free",
        "summary": "s", "valid_until": None, "deal_type": "free_tier",
        "provider": "google", "model_id": "gemma-4-26b-a4b-it",
        "claim_url": "https://openrouter.ai/x", "tiers": [],
        "billing": {"requires_card": False, "requires_deposit": False},
        "limits": {"rpm": 20, "rpd": 50},
    }
    deal.update(over)
    return deal


class FeedVision(unittest.TestCase):
    def test_live_catalog_states_vision_true(self):
        vision = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"] if m["supports_vision"] is True]
        self.assertTrue(vision, "vision-true models exist to label")

    def test_deal_record_carries_stated_vision_only(self):
        base = {"provider": "google", "model_id": "gemma-4-26b-a4b-it",
                "deal_type": "free_tier", "routable": True,
                "openrouter_id": "google/gemma-4-26b-a4b-it:free",
                "claim_url": "https://openrouter.ai/x",
                "summary": "s", "context_length": 262144,
                "supports_tools": True}
        record = publishers._deal_record(
            dict(base, supports_vision=True), {})
        self.assertIs(record["supports_vision"], True)
        record = publishers._deal_record(dict(base), {})
        self.assertIsNone(record["supports_vision"])
        record = publishers._deal_record(
            dict(base, supports_vision="yes"), {})
        self.assertIsNone(record["supports_vision"])

    def test_openrouter_deal_carries_vision(self):
        models = [{"id": "google/gemma-4-26b-a4b-it:free",
                   "provider": "google",
                   "model_id": "gemma-4-26b-a4b-it",
                   "name": "Gemma", "context_length": 262144,
                   "supports_tools": True, "supports_vision": True}]
        deals = extractor.openrouter_deals(
            models, {"provider_models": []}, {"entities": {}})
        self.assertIs(deals[0]["supports_vision"], True)

    def test_active_routable_repair_and_audit_mirror(self):
        active = {"google/gemma-4-26b-a4b-it:free": {
            "id": "google/gemma-4-26b-a4b-it:free",
            "supports_tools": True, "supports_vision": True,
            "context_length": 262144}}
        deals = [_deal()]
        problems = publishers.audit_feed(
            deals, set(active), active_models=active)
        self.assertTrue(any("supports_vision" in p for p in problems))
        publishers._repair_feed_stated(deals, active)
        self.assertIs(deals[0]["supports_vision"], True)
        self.assertEqual(publishers.audit_feed(
            deals, set(active), active_models=active), [])

    def test_legacy_repair_adds_honest_null(self):
        deals = [{"key": "a:b", "summary": "s"}]
        publishers._repair_feed_fields(deals)
        self.assertIsNone(deals[0]["supports_vision"])

    def test_audit_rejects_missing_and_non_bool_vision(self):
        deal = _deal()
        del deal["supports_vision"]
        problems = publishers.audit_feed([deal], set())
        self.assertTrue(any("missing supports_vision" in p
                            for p in problems))
        problems = publishers.audit_feed(
            [_deal(supports_vision="yes")], set())
        self.assertTrue(any("supports_vision" in p for p in problems))

    def test_credits_deal_uniform_vision_only(self):
        def catalog(visions):
            return {"providers_catalog": [{
                "provider_id": "byteplus", "name": "BytePlus",
                "access_section": "credits_only",
                "verification_status": "catalog_listed",
                "claim_url": "https://example.com",
                "models": [{
                    "id": f"m{i}", "context_length": 262144,
                    "supports_tools": None, "supports_vision": v,
                    "added_at": 1798000000,
                    "limits": {"grant_tokens_total": 500000,
                               "limit_note": "per model"},
                    "billing": {}, "tiers": [],
                } for i, v in enumerate(visions)]}]}
        deal = publishers.credit_offer_deals(catalog([True, True]))[0]
        self.assertIs(deal["supports_vision"], True)
        # Live BytePlus shape: 12 true / 5 false states no uniform
        # claim, so the provider-level deal publishes null.
        deal = publishers.credit_offer_deals(catalog([True, False]))[0]
        self.assertIsNone(deal["supports_vision"])
        deal = publishers.credit_offer_deals(catalog([None]))[0]
        self.assertIsNone(deal["supports_vision"])

    def test_telegram_card_states_vision(self):
        card = publishers._telegram_card(_deal(supports_vision=True))
        self.assertIn("vision: yes", card)


class PortalVision(unittest.TestCase):
    def test_vision_chip_and_filters_exist(self):
        self.assertIn('data-quick="vision"', INDEX)
        self.assertEqual(
            APP_JS.count('case "vision": return'), 2)

    def test_rendered_badges_only_when_stated_true(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available to run the portal JS")
        match = re.search(r"  function factBadges\(.*?\n  \}\n",
                          APP_JS, re.S)
        self.assertTrue(match)
        fmt = re.search(r"  function fmtGrantTokens\(.*?\n  \}\n",
                        APP_JS, re.S)
        script = (fmt.group(0) + match.group(0) + """
console.log(JSON.stringify(factBadges({supports_vision: true})));
console.log(JSON.stringify(factBadges({supports_vision: false})));
console.log(JSON.stringify(factBadges({supports_vision: null})));
console.log(JSON.stringify(factBadges({})));
""")
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, check=True).stdout.splitlines()
        self.assertIn("VISION", json.loads(out[0]))
        for line in out[1:]:
            self.assertNotIn("VISION", json.loads(line))

    def test_build_deals_carries_catalog_vision(self):
        # 2026-12-25 follow-up audit: 2 of the 3 vision-true
        # provider_models (nemotron-3-nano-omni, nemotron-3.5-super-vl)
        # were never announced in the feed, and buildDeals synthesized
        # their portal cards without supports_vision -- no VISION
        # badge and the vision quick filter showed 1 of 3.
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available to run the portal JS")
        match = re.search(r"  function buildDeals\(.*?\n  \}\n",
                          APP_JS, re.S)
        self.assertTrue(match)
        helpers = "".join(
            re.search(r"  function " + n + r"\(.*?" + r"\n  \}\n",
                      APP_JS, re.S).group(0)
            for n in ("chainPositions", "canonicalProviders", "alsoOnNames"))
        script = helpers + match.group(0) + """
var catalog = {provider_models: [
  {id: "nvidia/omni:free", provider: "nvidia", model_id: "omni",
   supports_tools: false, supports_vision: true},
  {id: "google/gemma:free", provider: "google", model_id: "gemma",
   supports_tools: true, supports_vision: true},
  {id: "liquid/lfm:free", provider: "liquid", model_id: "lfm",
   supports_tools: false, supports_vision: false}]};
var feed = {deals: [
  {key: "google:gemma", status: "active", routable: true,
   openrouter_id: "google/gemma:free", supports_vision: null},
  {key: "liquid:lfm", status: "active", routable: true,
   openrouter_id: "liquid/lfm:free", supports_vision: false}]};
console.log(JSON.stringify(buildDeals(feed, catalog).map(
  function (d) { return [d.openrouter_id, d.supports_vision]; })));
"""
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, check=True).stdout
        self.assertEqual(json.loads(out), [
            ["google/gemma:free", True],
            ["liquid/lfm:free", False],
            ["nvidia/omni:free", True]])


if __name__ == "__main__":
    unittest.main()
