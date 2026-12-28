"""Portal deal board order (live audit 2026-12-28).

buildDeals appends the never-announced catalog models after the
whole feed (6 of the 12 active deals that day, synthesized from
provider_models), and render() showed deals in that raw order:
under ALL the board ran active, expired, active... with 6 live
routable deals below every expired card. Active deals now sort
first, newest added first; expired deals follow, most recently
expired first. Missing/invalid timestamps sort oldest within
their group, never guessed.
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


class PortalDealOrder(unittest.TestCase):
    def test_active_first_newest_first_expired_last(self):
        match = re.search(r"  function sortDeals\(.*?^  \}\n",
                          APP_JS, re.S | re.M)
        self.assertTrue(match)
        script = match.group(0) + """
var deals = [
  {key: "feed:active-old", status: "active", added_at: 100},
  {key: "feed:expired-new", status: "expired", added_at: 900,
   expired_at: 950},
  {key: "feed:active-new", status: "active", added_at: 300},
  {key: "feed:expired-old", status: "expired", added_at: 50,
   expired_at: 60},
  {key: "synth:active-mid", status: "active", added_at: 200},
  {key: "feed:expired-no-stamp", status: "expired", added_at: 80},
  {key: "feed:active-no-stamp", status: "active"},
  {key: "feed:active-bad-stamp", status: "active", added_at: "x"}];
console.log(JSON.stringify(sortDeals(deals).map(
  function (d) { return d.key; })));
console.log(JSON.stringify(deals.map(function (d) { return d.key; })));
"""
        lines = _node(script).strip().splitlines()
        self.assertEqual(json.loads(lines[0]), [
            "feed:active-new", "synth:active-mid", "feed:active-old",
            "feed:active-no-stamp", "feed:active-bad-stamp",
            "feed:expired-new", "feed:expired-no-stamp",
            "feed:expired-old"])
        # The input order is not mutated.
        self.assertEqual(json.loads(lines[1])[0], "feed:active-old")

    def test_render_sorts_visible_deals(self):
        self.assertIn(
            "var visible = sortDeals(state.deals.filter(matches));",
            APP_JS)


if __name__ == "__main__":
    unittest.main()
