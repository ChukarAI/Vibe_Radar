"""Portal empty-banner honesty (live audit 2026-12-28).

The "NO SIGNALS MATCH" banner keyed only on the deal board, so
searching a provider with no feed deal -- ollama (30 models),
aihubmix (38), cloudflare (22), kilo (7, also keyless), gemini
(5), groq (4) -- showed the banner directly above the matching
provider/keyless cards. It now shows only when deals, providers,
keyless, and infra all came up empty.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()


def _node(script):
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node not available to run the portal JS")
    return subprocess.run([node, "-e", script], capture_output=True,
                          text=True, check=True).stdout


class PortalEmptyState(unittest.TestCase):
    def test_banner_only_when_every_section_empty(self):
        match = re.search(r"  function nothingMatches\(.*?^  \}\n",
                          APP_JS, re.S | re.M)
        self.assertTrue(match)
        script = match.group(0) + """
console.log(JSON.stringify([
  nothingMatches(0, 0, 0),
  nothingMatches(1, 0, 0),
  nothingMatches(0, 1, 0),
  nothingMatches(0, 0, 1),
  nothingMatches(0, 30, 2),
  nothingMatches(undefined, null, NaN)]));
"""
        self.assertEqual(json.loads(_node(script)),
                         [True, False, False, False, False, True])

    def test_render_wires_all_section_counts(self):
        self.assertIn("var providersShown = renderProviders();", APP_JS)
        self.assertIn("var staticShown = renderStatic();", APP_JS)
        self.assertIn(
            "els.empty.hidden = !nothingMatches(\n"
            "      visible.length, providersShown, staticShown);",
            APP_JS)
        self.assertIn("return shown;", APP_JS)
        self.assertIn("return keylessShown + infraShown;", APP_JS)
        # The old deal-only keying must not come back.
        self.assertNotIn("els.empty.hidden = visible.length > 0;",
                         APP_JS)

    def test_live_catalog_has_deal_less_providers_with_models(self):
        # The audit shape: providers carrying models whose name
        # appears in no feed deal and no provider_models entry, so
        # a search for them yields 0 deals but matching cards.
        catalog = json.loads(
            (ROOT / "docs" / "catalog.json").read_text())
        feed = json.loads((ROOT / "docs" / "feed.json").read_text())
        deal_text = json.dumps(feed.get("deals", [])).lower()
        deal_text += json.dumps(
            catalog.get("provider_models", [])).lower()
        deal_less = [p["provider_id"]
                     for p in catalog["providers_catalog"]
                     if p["models"]
                     and p["provider_id"] not in deal_text]
        self.assertTrue(
            deal_less,
            "expected at least one deal-less provider with models")


if __name__ == "__main__":
    unittest.main()
