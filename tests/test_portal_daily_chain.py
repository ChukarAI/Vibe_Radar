"""Portal daily_free_chain visibility (live audit 2026-12-28).

daily_free_chain is the ordered fallback walk Router tries (8 of
the 9 provider_models that day, quality-ranked), yet the portal
rendered and searched it nowhere: the deal board sorts by
added_at and provider rows by identity, so a reader could not
tell which models are in the chain or in what order they would
be tried. Position now badges as DAILY CHAIN #n on deal cards
and provider/keyless model rows, and "daily chain" search finds
exactly the chained models. Expired deals stay historical and
models outside the chain render nothing.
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


def _extract(name):
    match = re.search(r"  function %s\(.*?^  \}\n" % name,
                      APP_JS, re.S | re.M)
    assert match, name
    return match.group(0)


class PortalDailyChain(unittest.TestCase):
    def test_positions_parse_first_wins_junk_ignored(self):
        script = _extract("chainPositions") + """
var catalog = {daily_free_chain: [
  "openrouter/google/gemma-4-26b-a4b-it:free",
  "openrouter/nvidia/nemotron-3.5-super-vl:free",
  "openrouter/google/gemma-4-26b-a4b-it:free",
  "", "noslash", "/leading", "trailing/", 42, null]};
console.log(JSON.stringify(chainPositions(catalog)));
console.log(JSON.stringify(chainPositions(null)));
console.log(JSON.stringify(chainPositions({})));
"""
        lines = _node(script).strip().splitlines()
        self.assertEqual(json.loads(lines[0]), {
            "openrouter|google/gemma-4-26b-a4b-it:free": 1,
            "openrouter|nvidia/nemotron-3.5-super-vl:free": 2})
        self.assertEqual(json.loads(lines[1]), {})
        self.assertEqual(json.loads(lines[2]), {})

    def test_badge_only_for_positive_integer_position(self):
        script = """
function el(tag, className, text) {
  return {tag: tag, className: className, textContent: text};
}
""" + _extract("chainBadges") + """
[1, 8, 0, -1, 1.5, "2", null, undefined].forEach(function (pos) {
  var badges = chainBadges({chain_position: pos});
  console.log(JSON.stringify(badges.map(function (b) {
    return b.textContent;
  })));
});
console.log(JSON.stringify(chainBadges(null)));
console.log(JSON.stringify(chainBadges({})));
"""
        lines = _node(script).strip().splitlines()
        self.assertEqual([json.loads(x) for x in lines], [
            ["DAILY CHAIN #1"], ["DAILY CHAIN #8"],
            [], [], [], [], [], [], [], []])

    def test_search_keywords_carry_chain_only_when_stated(self):
        self.assertIn('"daily chain fallback"', APP_JS)
        self.assertIn("model.chain_position", APP_JS)

    def test_deal_and_model_rows_render_badge(self):
        self.assertIn("var quality = chainBadges(deal)", APP_JS)
        self.assertIn(
            "chainBadges(model).forEach(function (b) "
            "{ badges.appendChild(b); });", APP_JS)

    def test_build_deals_joins_live_position_expired_cleared(self):
        self.assertIn("var chainPos = chainPositions(catalog);", APP_JS)
        self.assertIn(
            'chain_position: chainPos["openrouter|" + m.id] || null,',
            APP_JS)
        self.assertIn(
            'd.chain_position = chainPos["openrouter|" + m.id] || null;',
            APP_JS)
        self.assertIn(
            'd.chain_position = chainPos[d.provider + "|" + d.model_id]'
            " || null;", APP_JS)
        # The final else clears expired/historical deals.
        self.assertIn("      } else {\n        d.chain_position = null;",
                      APP_JS)

    def test_init_stamps_provider_and_keyless_rows(self):
        self.assertIn(
            "m.chain_position = chainPos[p.provider_id + \"|\" + m.id]",
            APP_JS)
        self.assertIn(
            "m.chain_position = chainPos[ep.provider_id + \"|\" + m.id]",
            APP_JS)

    def test_live_chain_models_all_resolve(self):
        catalog = json.loads((ROOT / "docs" / "catalog.json").read_text())
        chain = catalog["daily_free_chain"]
        self.assertTrue(chain)
        routes = {(p["provider_id"], m["id"])
                  for p in catalog["providers_catalog"]
                  for m in p["models"]}
        for entry in chain:
            provider, model_id = entry.split("/", 1)
            self.assertIn((provider, model_id), routes)


if __name__ == "__main__":
    unittest.main()
