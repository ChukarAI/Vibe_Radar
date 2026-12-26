"""Portal canonical-siblings visibility (2026-12-26).

Live audit: canonical_siblings is stated on every catalog model and
nonempty for 6 of 191 (3 BazaarLink pairs: bare zero-priced id +
vendor :free route to the same canonical model). Both routes are
real and stay published, but the portal rendered them as unrelated
models. The sibling ids now render verbatim as a "Same model also
listed as" fact line on model rows (provider + keyless, via
modelRow) and deal cards; deal cards join canonical_siblings from
the live catalog model in buildDeals (feed deals carry none,
expired stays historical). Empty/absent/non-string renders nothing.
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


class PortalCanonicalSiblings(unittest.TestCase):
    def test_live_catalog_has_sibling_pairs_to_show(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        nonempty = [m for m in models if m["canonical_siblings"]]
        self.assertTrue(nonempty)
        # Every stated sibling is itself a published route of the
        # same provider, so the line never names a phantom model.
        for p in CATALOG["providers_catalog"]:
            ids = {m["id"] for m in p["models"]}
            for m in p["models"]:
                for sib in m["canonical_siblings"]:
                    self.assertIn(sib, ids)

    def test_line_only_for_stated_sibling_ids(self):
        match = re.search(r"  function siblingLines\(.*?\n  \}\n",
                          APP_JS, re.S)
        self.assertTrue(match)
        script = match.group(0) + """
function show(obj) { return siblingLines(obj); }
console.log(JSON.stringify(show(
  {canonical_siblings: ["reflection/beam-contributor:free"]})));
console.log(JSON.stringify(show(
  {canonical_siblings: ["a", " b "]})));
console.log(JSON.stringify(show({canonical_siblings: []})));
console.log(JSON.stringify(show({})));
console.log(JSON.stringify(show({canonical_siblings: null})));
console.log(JSON.stringify(show({canonical_siblings: "a"})));
console.log(JSON.stringify(show({canonical_siblings: ["", 3]})));
"""
        lines = _node(script).strip().splitlines()
        self.assertEqual(
            json.loads(lines[0]),
            ["Same model also listed as: "
             "reflection/beam-contributor:free"])
        self.assertEqual(json.loads(lines[1]),
                         ["Same model also listed as: a, b"])
        for line in lines[2:]:
            self.assertEqual(json.loads(line), [])

    def test_deal_join_and_both_surfaces_render(self):
        # Synthesized deals copy the siblings; active feed deals
        # join the live catalog value (expired stays historical).
        self.assertIn("canonical_siblings: m.canonical_siblings",
                      APP_JS)
        self.assertIn("d.canonical_siblings = "
                      "Array.isArray(m.canonical_siblings)", APP_JS)
        # Both surfaces render the line (keyless via modelRow).
        self.assertIn("appendSiblingLines(card, deal)", APP_JS)
        self.assertIn("appendSiblingLines(row, model)", APP_JS)


if __name__ == "__main__":
    unittest.main()
