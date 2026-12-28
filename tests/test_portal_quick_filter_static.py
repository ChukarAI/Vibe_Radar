"""Portal quick-filter consistency for keyless/infra (live audit
2026-12-28).

Quick filters narrowed deals and provider models but not the
keyless/infra sections: keyless models carry the same
billing/tools/vision/tier/role fields, yet all 11 rendered under
every quick filter (TOOLS showed the 8 stated-no-tools models,
STRONG the 10 non-strong, FREE CREDITS/DISCOUNTS/CODE all 11
although none match), a search matching one keyless model showed
its whole endpoint, and all 19 infra cards stayed under every
filter. Keyless rows now filter like provider rows; infra matches
only NO CARD on a stated card === false, since it carries no
deposit/tools/vision/tier/role/offer field to match the rest.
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


class PortalQuickFilterStatic(unittest.TestCase):
    def test_keyless_visible_models_quick_and_search(self):
        script = """
var state = {quick: "all", query: ""};
function normSearch(s) { return String(s || "").toLowerCase(); }
function queryMatches(hay) {
  var q = normSearch(state.query);
  return !q || normSearch(hay).indexOf(q) !== -1;
}
function modelKeywords(m) { return m.id; }
""" + _extract("modelMatchesQuick") \
            + _extract("keylessVisibleModels") + """
var models = [
  {id: "a-tools", supports_tools: true, supports_vision: false,
   tier: "strong", role_hint: "chat",
   billing: {offer_type: "free_tier", requires_card: false,
             requires_deposit: false}},
  {id: "b-plain", supports_tools: false, supports_vision: true,
   tier: null, role_hint: "vision",
   billing: {offer_type: "free_tier", requires_card: false,
             requires_deposit: false}},
  {id: "c-junk"}, null, "d-string", {supports_tools: true}];
function ids(quick, query) {
  state.quick = quick; state.query = query || "";
  return keylessVisibleModels(models, "kilo keyless")
    .map(function (m) { return m.id; });
}
console.log(JSON.stringify(ids("all")));
console.log(JSON.stringify(ids("tools")));
console.log(JSON.stringify(ids("vision")));
console.log(JSON.stringify(ids("strong")));
console.log(JSON.stringify(ids("free_credits")));
console.log(JSON.stringify(ids("discounts")));
console.log(JSON.stringify(ids("code")));
console.log(JSON.stringify(ids("no_card")));
console.log(JSON.stringify(ids("all", "b-plain")));
console.log(JSON.stringify(ids("all", "kilo")));
console.log(JSON.stringify(ids("tools", "b-plain")));
console.log(JSON.stringify(keylessVisibleModels(null, "x")));
"""
        lines = _node(script).strip().splitlines()
        got = [json.loads(x) for x in lines]
        self.assertEqual(got, [
            ["a-tools", "b-plain", "c-junk"],
            ["a-tools"],
            ["b-plain"],
            ["a-tools"],
            [],
            [],
            [],
            ["a-tools", "b-plain"],
            ["b-plain"],
            ["a-tools", "b-plain", "c-junk"],
            [],
            [],
        ])

    def test_infra_matches_only_stated_no_card(self):
        script = """
var state = {quick: "all"};
""" + _extract("infraMatchesQuick") + """
var entries = [{card: false}, {card: true}, {card: null}, {}];
["all", "no_card", "no_deposit", "free_credits", "discounts",
 "tools", "vision", "strong", "code"].forEach(function (quick) {
  state.quick = quick;
  console.log(JSON.stringify(entries.map(infraMatchesQuick)));
});
console.log(JSON.stringify(infraMatchesQuick(null)));
"""
        lines = _node(script).strip().splitlines()
        got = [json.loads(x) for x in lines]
        self.assertEqual(got[0], [True, True, True, True])
        self.assertEqual(got[1], [True, False, False, False])
        for row in got[2:9]:
            self.assertEqual(row, [False, False, False, False])
        self.assertEqual(got[9], False)

    def test_render_static_wires_filters(self):
        static = _extract("renderStatic")
        self.assertIn("keylessVisibleModels(allModels, endpointHay)",
                      static)
        self.assertIn("keylessCard(ep, visible)", static)
        self.assertIn('if (state.quick !== "all") return;', static)
        self.assertIn("if (!infraMatchesQuick(e)) return;", static)
        self.assertIn("function keylessCard(endpoint, visibleModels)",
                      APP_JS)

    def test_live_keyless_and_infra_carry_decidable_fields(self):
        catalog = json.loads((ROOT / "docs" / "catalog.json").read_text())
        keyless = [m for ep in catalog["keyless_endpoints"]
                   for m in ep["models"]]
        self.assertTrue(keyless)
        for model in keyless:
            # Every keyless model states the fields the quick
            # filter decides on, so filtering never guesses.
            self.assertIn("supports_tools", model)
            self.assertIn("supports_vision", model)
            self.assertIn("tier", model)
            self.assertIn("role_hint", model)
            self.assertIn("offer_type", model["billing"])
        for entry in catalog["infra_catalog"]:
            self.assertIn(entry["card"], (True, False, None))


if __name__ == "__main__":
    unittest.main()
