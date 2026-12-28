"""Keyless identity visibility + feed legacy field presence
(2026-12-25).

Live audit: the Kilo keyless card rendered KEYLESS · LIVE over a
bare comma list of model names while 6 of its 7 models carry
identity=suspect (1 verified) -- the suspect verdicts existed in
keyless_endpoints but never reached the page. Separately, 2 of 15
feed deals (z-ai/glm-5.3, the Pollinations keyless tombstone)
published without category/context_length/supports_tools/source/
social_post because the expired-entry record builder in update_feed
omitted them; glm-5.3's own summary states 1,048,576 ctx and
tools: yes, yet the portal showed neither.
"""
import copy
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import config, publishers

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())
FEED = json.loads((ROOT / "docs" / "feed.json").read_text())
FIELDS = ("category", "context_length", "supports_tools", "source",
          "social_post")


def extract(name):
    match = re.search(rf"  function {name}\(.*?\n  \}}\n", APP_JS, re.S)
    assert match, f"{name} not found in app.js"
    return match.group(0)


class PortalKeylessIdentity(unittest.TestCase):
    def test_live_catalog_has_suspect_keyless_models(self):
        suspect = [m for e in CATALOG["keyless_endpoints"]
                   for m in e.get("models", [])
                   if isinstance(m, dict) and m.get("identity") == "suspect"]
        self.assertTrue(suspect, "suspect keyless models exist to label")

    def test_rendered_card_shows_suspect_count_and_badges(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available to run the portal JS")
        script = """
global.document = { createElement: function (tag) {
  return { tag: tag, className: "", textContent: "", children: [],
           appendChild: function (c) { this.children.push(c); },
           addEventListener: function () {} };
} };
function copyText() {}
var state = { canonicalProviders: {} };
""" + "".join(extract(n) for n in (
            "el", "fmtCtx", "fmtGrantTokens", "fmtAgo", "factBadges",
            "chainBadges", "aliasBadges", "roleBadges", "qualityBadges",
            "reliabilityBadges", "limitSource", "limitSourceBadges",
            "limitBasis", "limitBasisBadges",
            "freshnessBadges",
            "keylessFreshnessLines", "appendFreshnessLines",
            "identityBadge",
            "tierLines", "appendTierLines",
            "limitLines", "appendLimitLines",
            "identityNoteLines", "appendIdentityNoteLines",
            "siblingLines", "appendSiblingLines",
            "alsoOnNames", "alsoOnLines", "appendAlsoOnLines",
            "wireLabel", "wireBadge", "ownProvider",
            "modelRow",
            "keylessCard")) + """
function text(node) {
  return [node.textContent].concat(node.children.map(text)).join(" | ");
}
var kilo = { name: "Kilo Gateway", status: "live",
             base_url: "https://example.com/v1",
             models: [
               { id: "a/free", identity: "suspect",
                 identity_notes: "echo mismatch" },
               { id: "b/free", identity: "suspect" },
               { id: "c/free", identity: "verified" } ] };
var clean = { name: "Clean", status: "live",
              base_url: "https://example.com/v1",
              models: [ { id: "d", identity: "verified" } ] };
console.log(text(keylessCard(kilo)));
console.log(text(keylessCard(clean)));
"""
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, check=True).stdout.splitlines()
        self.assertIn("KEYLESS · LIVE", out[0])
        self.assertIn("2/3 IDENTITY SUSPECT", out[0])
        self.assertEqual(out[0].count("SUSPECT"), 3)  # header + 2 rows
        self.assertIn("IDENTITY VERIFIED", out[0])
        self.assertIn("Identity note: echo mismatch", out[0])
        self.assertNotIn("IDENTITY SUSPECT", out[1])
        self.assertIn("IDENTITY VERIFIED", out[1])


class FeedLegacyFields(unittest.TestCase):
    def test_repair_restores_stated_claim_and_honest_defaults(self):
        deals = [
            {"key": "z-ai:glm-5.3", "routable": True,
             "openrouter_id": "z-ai/glm-5.3:free",
             "summary": "Z.ai: GLM 5.3 (free) is now free on "
                        "OpenRouter (1,048,576 ctx, tools: yes)."},
            {"key": "keyless:Pollinations Text", "routable": False,
             "openrouter_id": "",
             "summary": "OpenAI-compatible, no key required."},
            {"key": "x:y", "category": "llm_api", "context_length": 5,
             "supports_tools": False, "source": "llm",
             "social_post": "kept", "summary": "untouched"},
        ]
        publishers._repair_feed_fields(deals)
        glm, poll, kept = deals
        self.assertEqual(glm["context_length"], 1048576)
        self.assertIs(glm["supports_tools"], True)
        self.assertEqual(glm["source"], "openrouter")
        self.assertEqual(glm["category"], config.CATEGORY_LLM_API)
        self.assertEqual(glm["social_post"], "")
        self.assertEqual(poll["context_length"], 0)
        self.assertIsNone(poll["supports_tools"])
        self.assertEqual(poll["source"], "")
        self.assertEqual(kept["context_length"], 5)
        self.assertEqual(kept["social_post"], "kept")
        problems = publishers.audit_feed(
            [dict(d, status="expired", valid_until=None,
                  limits={}, billing={}) for d in deals], set())
        self.assertEqual(
            [p for p in problems if "missing" in p], [])

    def test_audit_rejects_missing_fields(self):
        problems = publishers.audit_feed(
            [{"key": "a:b", "status": "expired"}], set())
        for field in FIELDS:
            self.assertTrue(any(f"missing {field}" in p
                                for p in problems), field)

    def test_expired_entry_record_carries_full_fields(self):
        entry = {
            "id": "z-ai/glm-5.3:free", "provider": "z-ai",
            "model_id": "glm-5.3", "context_length": 1048576,
            "supports_tools": True, "added_at": 1797678796,
            "expired_at": 1797883161, "reason": "repeated_failures",
            "summary": "Z.ai: GLM 5.3 (free) is now free on "
                       "OpenRouter (1,048,576 ctx, tools: yes).",
        }
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.json"
            with mock.patch.object(config, "FEED_PATH", feed_path):
                feed = publishers.update_feed([], [entry], {})
        deal = feed["deals"][0]
        for field in FIELDS:
            self.assertIn(field, deal)
        self.assertEqual(deal["context_length"], 1048576)
        self.assertIs(deal["supports_tools"], True)
        self.assertEqual(deal["source"], "openrouter")

    def test_live_feed_repairs_to_full_fields(self):
        deals = copy.deepcopy(FEED["deals"])
        publishers._repair_feed_fields(deals)
        for deal in deals:
            for field in FIELDS:
                self.assertIn(field, deal, deal.get("key"))


if __name__ == "__main__":
    unittest.main()
