"""Portal coding/webdev rating visibility (2026-12-26).

Live audit: coding_rating is stated on 87 of 191 catalog models and
webdev_rating on 75, both raw LMArena scales stored separately from
the overall tier, yet the portal rendered neither -- a coding user
saw only the overall QUALITY tier. Each rating badges as itself
with its source in the title (scales never blended), deal cards
join both from the live catalog model in buildDeals (feed deals
carry neither field), and an uncovered model renders nothing.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())


def _node(script):
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node not available to run the portal JS")
    return subprocess.run([node, "-e", script], capture_output=True,
                          text=True, check=True).stdout


class PortalCodingWebdev(unittest.TestCase):
    def test_live_catalog_has_ratings_to_show(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any(
            isinstance(m["coding_rating"], (int, float))
            and m["coding_source"] for m in models))
        self.assertTrue(any(
            isinstance(m["webdev_rating"], (int, float))
            and m["webdev_source"] for m in models))

    def test_badges_only_when_rating_stated(self):
        match = re.search(r"  function qualityBadges\(.*?\n  \}\n",
                          APP_JS, re.S)
        self.assertTrue(match)
        script = """
function el(tag, className, text) {
  return {tag: tag, className: className, text: text};
}
""" + match.group(0) + """
function show(obj) {
  return qualityBadges(obj).map(function (b) {
    return [b.className, b.text, b.title || null];
  });
}
console.log(JSON.stringify(show({
  tier: "strong", quality_source: "lmarena:overall@x",
  coding_rating: 1522.3, coding_source: "lmarena:coding@x",
  webdev_rating: 1407.1, webdev_source: "lmarena:webdev@x"})));
console.log(JSON.stringify(show({
  tier: null, coding_rating: null, webdev_rating: null})));
console.log(JSON.stringify(show({
  coding_rating: 0, webdev_rating: "1500"})));
"""
        lines = _node(script).strip().splitlines()
        rated = json.loads(lines[0])
        self.assertIn(["badge fact", "CODING 1522",
                       "lmarena:coding@x — compare coding-to-coding only"],
                      rated)
        self.assertIn(["badge fact", "WEBDEV 1407",
                       "lmarena:webdev@x — separate pool/scale"], rated)
        self.assertEqual(json.loads(lines[1]), [])
        self.assertEqual(json.loads(lines[2]), [])

    def test_deal_cards_join_ratings_from_catalog(self):
        # Synthesized deals copy the fields; active feed deals join
        # the live catalog values (expired stays historical).
        self.assertIn("coding_rating: m.coding_rating", APP_JS)
        self.assertIn("webdev_rating: m.webdev_rating", APP_JS)
        self.assertIn("d.coding_rating = (typeof m.coding_rating", APP_JS)
        self.assertIn("d.webdev_rating = (typeof m.webdev_rating", APP_JS)
        self.assertIn("d.coding_source = m.coding_source", APP_JS)
        self.assertIn("d.webdev_source = m.webdev_source", APP_JS)


if __name__ == "__main__":
    unittest.main()
