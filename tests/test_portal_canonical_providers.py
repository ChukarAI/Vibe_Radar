"""Portal cross-provider canonical visibility (2026-12-26).

Live audit: canonical_id groups the same model across providers
(25 canonical models on 2+ providers, 77 of 191 catalog models;
nemotron-3-nano-omni alone on 6), yet every surface rendered a model
only under the provider being looked at. The other provider names
now render as a "Same model also on" fact line on provider/keyless
model rows and deal cards (buildDeals joins from the live catalog;
expired deals stay historical). A model on one provider only, or
with no stated canonical_id, renders nothing.
"""
import collections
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


class PortalCanonicalProviders(unittest.TestCase):
    def test_live_catalog_has_cross_provider_groups(self):
        groups = collections.defaultdict(set)
        for p in CATALOG["providers_catalog"]:
            for m in p["models"]:
                groups[m["canonical_id"]].add(p["provider_id"])
        multi = {k: v for k, v in groups.items() if len(v) > 1}
        self.assertTrue(multi)
        # Every keyless/provider model carries a canonical_id, so the
        # line can resolve on every row that has another route.
        for p in CATALOG["providers_catalog"]:
            for m in p["models"]:
                self.assertTrue(m["canonical_id"])
        for ep in CATALOG["keyless_endpoints"]:
            for m in ep["models"]:
                self.assertTrue(m["canonical_id"])

    def test_index_excludes_own_provider_and_dedupes(self):
        script = (_extract("canonicalProviders")
                  + _extract("alsoOnNames")
                  + _extract("alsoOnLines") + """
var catalog = {providers_catalog: [
  {provider_id: "openrouter", name: "OpenRouter", models: [
    {id: "a/x:free", canonical_id: "x"},
    {id: "a/y:free", canonical_id: "y"}]},
  {provider_id: "kilo", name: "Kilo Gateway", models: [
    {id: "a/x:free", canonical_id: "x"}]},
  {provider_id: "bazaarlink", name: "BazaarLink", models: [
    {id: "x-free", canonical_id: "x"},
    {id: "a/x-free:free", canonical_id: "x"},
    {id: "z", canonical_id: null},
    {id: "w"}]},
  {provider_id: "empty", name: "Empty", models: []},
  null
]};
var map = canonicalProviders(catalog);
console.log(JSON.stringify(alsoOnNames(map, "x", "openrouter")));
console.log(JSON.stringify(alsoOnNames(map, "x", "kilo")));
console.log(JSON.stringify(alsoOnNames(map, "y", "openrouter")));
console.log(JSON.stringify(alsoOnNames(map, null, "openrouter")));
console.log(JSON.stringify(alsoOnNames(map, "missing", "openrouter")));
console.log(JSON.stringify(alsoOnNames(null, "x", "openrouter")));
console.log(JSON.stringify(alsoOnLines(
  {also_on: ["Kilo Gateway", " BazaarLink "]})));
console.log(JSON.stringify(alsoOnLines({also_on: []})));
console.log(JSON.stringify(alsoOnLines({})));
console.log(JSON.stringify(alsoOnLines({also_on: ["", 3]})));
""")
        lines = _node(script).strip().splitlines()
        self.assertEqual(json.loads(lines[0]),
                         ["Kilo Gateway", "BazaarLink"])
        self.assertEqual(json.loads(lines[1]),
                         ["OpenRouter", "BazaarLink"])
        for line in lines[2:6]:
            self.assertEqual(json.loads(line), [])
        self.assertEqual(json.loads(lines[6]),
                         ["Same model also on: Kilo Gateway, BazaarLink"])
        for line in lines[7:]:
            self.assertEqual(json.loads(line), [])

    def test_deal_join_and_all_surfaces_render(self):
        # Synthesized deals and active feed deals join the live
        # cross-provider routes (expired stays historical); a
        # non-OpenRouter feed deal resolves via its own provider.
        self.assertIn('also_on: alsoOnNames(canonMap, m.canonical_id, '
                      '"openrouter")', APP_JS)
        self.assertIn('d.also_on = alsoOnNames(canonMap, '
                      'm.canonical_id, "openrouter")', APP_JS)
        self.assertIn("canonByRoute[d.provider", APP_JS)
        # All three surfaces render the line (keyless via modelRow,
        # which needs the row's own provider to exclude it).
        self.assertIn("appendAlsoOnLines(card, deal)", APP_JS)
        self.assertIn("appendAlsoOnLines(row, { also_on: alsoOnNames(",
                      APP_JS)
        self.assertIn("modelRow(m, endpoint.provider_id)", APP_JS)
        self.assertIn("modelRow(m, provider.provider_id)", APP_JS)
        self.assertIn("state.canonicalProviders = "
                      "canonicalProviders(catalog)", APP_JS)


if __name__ == "__main__":
    unittest.main()
