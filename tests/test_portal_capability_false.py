"""Portal stated-false capability visibility (live audit 2026-12-28).

supports_tools is stated false on 31 of 189 live catalog models
and supports_vision false on 66 (81 models either way, 16 both),
yet only the true side badged: a stated "no tools / no vision"
route rendered exactly like the 79/67 models where the provider
states nothing, so badge absence could not be read as either.
Stated false now badges NO TOOLS / NO VISION beside the true
badges in factBadges (model rows and deal cards share it; the
old deal-meta TOOLS: YES/NO line and the model-row TOOLS chip
were the duplicate renderings and are gone). Unstated or
non-boolean values still render nothing. Search keywords stay
true-only on purpose: the substring matcher cannot express
negation, so a "no tools" keyword would make a plain "tools"
search return the no-tools models.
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


class PortalCapabilityFalse(unittest.TestCase):
    def test_live_catalog_false_and_unstated_both_exist(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(models)
        for field in ("supports_tools", "supports_vision"):
            stated_false = [m for m in models if m[field] is False]
            unstated = [m for m in models if m[field] is None]
            # The gap is real only while both shapes publish: a
            # stated false must not render like an unstated null.
            self.assertTrue(stated_false, field)
            self.assertTrue(unstated, field)
            for m in models:
                self.assertIn(m[field], (True, False, None))

    def test_badges_state_both_ways_only_when_stated(self):
        script = _extract("fmtGrantTokens") + _extract("factBadges") + """
console.log(JSON.stringify(factBadges(
  {supports_tools: true, supports_vision: true})));
console.log(JSON.stringify(factBadges(
  {supports_tools: false, supports_vision: false})));
console.log(JSON.stringify(factBadges(
  {supports_tools: false, supports_vision: true})));
console.log(JSON.stringify(factBadges(
  {supports_tools: null, supports_vision: null})));
console.log(JSON.stringify(factBadges({})));
console.log(JSON.stringify(factBadges(
  {supports_tools: "false", supports_vision: 0})));
"""
        out = [json.loads(line) for line in _node(script).splitlines()]
        self.assertEqual(out[0], ["TOOLS", "VISION"])
        self.assertEqual(out[1], ["NO TOOLS", "NO VISION"])
        self.assertEqual(out[2], ["NO TOOLS", "VISION"])
        # Unstated / absent / non-boolean never invents a claim.
        for badges in out[3:]:
            self.assertEqual(badges, [])

    def test_no_duplicate_tools_rendering(self):
        # One rendering site: the old deal-meta TOOLS: YES/NO line
        # and model-row TOOLS chip would double-badge beside
        # factBadges.
        self.assertNotIn("TOOLS: ", APP_JS)
        self.assertEqual(APP_JS.count('out.push("TOOLS")'), 1)
        self.assertEqual(APP_JS.count('out.push("NO TOOLS")'), 1)
        self.assertEqual(APP_JS.count('out.push("NO VISION")'), 1)

    def test_search_keywords_stay_true_only(self):
        helpers = "".join(_extract(n) for n in
                          ("limitSource", "limitBasis", "modelKeywords"))
        script = helpers + """
console.log(JSON.stringify([
  modelKeywords({id: "a", supports_tools: true,
                 supports_vision: true}),
  modelKeywords({id: "b", supports_tools: false,
                 supports_vision: false}),
  modelKeywords({id: "c"})]));
"""
        out = json.loads(_node(script))
        self.assertIn("tools", out[0])
        self.assertIn("vision", out[0])
        for hay in out[1:]:
            self.assertNotIn("tools", hay)
            self.assertNotIn("vision", hay)


if __name__ == "__main__":
    unittest.main()
