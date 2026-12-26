"""Portal freshness visibility (2026-12-26).

Live audit: last_verified is stated on 66 of 191 catalog models
(ages 0h to 108h, 11 over 24h) and last_discovery_at on all 34
providers (tokenrouter 236h old and stale, atria 66h), yet neither
rendered anywhere -- a model last probed ok 4 days ago looked
exactly like one verified this sweep, and a STALE provider card
gave no age. Model rows and deal cards now badge the verified age
(suspect class past the 7-day stale horizon, exact date in the
title); provider and keyless cards carry a freshness fact line.
Unstated timestamps render nothing.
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


def _extract(name):
    match = re.search(r"  function " + name + r"\(.*?\n  \}\n",
                      APP_JS, re.S)
    assert match, name
    return match.group(0)


class PortalFreshness(unittest.TestCase):
    def test_live_catalog_states_freshness(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any(m.get("last_verified") for m in models))
        self.assertTrue(all(p.get("last_discovery_at")
                            for p in CATALOG["providers_catalog"]))
        for ep in CATALOG["keyless_endpoints"]:
            self.assertIn("last_verified", ep)

    def test_badge_and_lines(self):
        script = ("""
function el(tag, cls, text) {
  return {tag: tag, className: cls, textContent: text, title: ""};
}
""" + _extract("fmtAgo") + _extract("freshnessBadges")
            + _extract("providerFreshnessLines")
            + _extract("keylessFreshnessLines") + """
var now = Math.floor(Date.now() / 1000);
function show(b) {
  return b.length ? [b[0].className, b[0].textContent, b[0].title] : [];
}
console.log(JSON.stringify(show(freshnessBadges(
  {last_verified: now - 3 * 3600}))));
console.log(JSON.stringify(show(freshnessBadges(
  {last_verified: now - 9 * 86400}))));
console.log(JSON.stringify(freshnessBadges({last_verified: null})));
console.log(JSON.stringify(freshnessBadges({})));
console.log(JSON.stringify(freshnessBadges({last_verified: "soon"})));
console.log(JSON.stringify(providerFreshnessLines(
  {last_discovery_at: now - 236 * 3600,
   last_probe_ok_at: now - 300 * 3600})));
console.log(JSON.stringify(providerFreshnessLines(
  {last_discovery_at: now - 1800})));
console.log(JSON.stringify(providerFreshnessLines({})));
console.log(JSON.stringify(keylessFreshnessLines(
  {last_verified: now - 3600, last_probe_at: now - 3600,
   last_probe_outcome: "ok"})));
console.log(JSON.stringify(keylessFreshnessLines(
  {last_verified: null, last_probe_at: now - 2 * 86400,
   last_probe_outcome: "dead"})));
console.log(JSON.stringify(keylessFreshnessLines({})));
""")
        lines = _node(script).strip().splitlines()
        fresh = json.loads(lines[0])
        self.assertEqual(fresh[0], "badge fact")
        self.assertEqual(fresh[1], "VERIFIED 3H AGO")
        self.assertTrue(fresh[2].startswith("last successful probe 20"))
        stale = json.loads(lines[1])
        self.assertEqual(stale[0], "badge identity-suspect")
        self.assertEqual(stale[1], "VERIFIED 9D AGO")
        for line in lines[2:5]:
            self.assertEqual(json.loads(line), [])
        self.assertEqual(json.loads(lines[5]),
                         ["Catalog checked 9D AGO · last ok probe 12D AGO"])
        self.assertEqual(json.loads(lines[6]), ["Catalog checked 30M AGO"])
        self.assertEqual(json.loads(lines[7]), [])
        self.assertEqual(json.loads(lines[8]), ["Verified 1H AGO"])
        self.assertEqual(json.loads(lines[9]),
                         ["last probe 2D AGO (dead)"])
        self.assertEqual(json.loads(lines[10]), [])

    def test_deal_join_and_all_surfaces_render(self):
        # Synthesized deals copy it, active feed deals join the live
        # catalog value (expired stays historical: the join is inside
        # the active-only branch).
        self.assertIn("last_verified: m.last_verified,", APP_JS)
        self.assertIn("d.last_verified = (typeof m.last_verified "
                      '=== "number")', APP_JS)
        # Deal cards, model rows (provider + keyless), provider and
        # keyless cards all render freshness.
        self.assertIn(".concat(freshnessBadges(deal))", APP_JS)
        self.assertIn("freshnessBadges(model).forEach", APP_JS)
        self.assertIn("appendFreshnessLines(card, "
                      "providerFreshnessLines(provider))", APP_JS)
        self.assertIn("appendFreshnessLines(card, "
                      "keylessFreshnessLines(endpoint))", APP_JS)


if __name__ == "__main__":
    unittest.main()
