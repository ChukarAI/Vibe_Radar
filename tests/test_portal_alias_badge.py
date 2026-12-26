"""Portal rolling-alias badge (2026-12-26).

Live audit: is_alias is stated on every catalog model and true for
3 of 191 (1 of 10 provider_models, 1 of 11 keyless), marking a
rolling ~vendor/model-latest route that resolves to whatever build
is newest upstream, not a pinned model, and carries no benchmark
tier. The portal rendered those routes exactly like concrete
models. Only a stated true badges as ROLLING ALIAS (false/absent
stays silent); deal cards join is_alias from the live catalog
model in buildDeals (feed deals carry no alias flag), and model
rows (provider + keyless, via modelRow) badge it directly.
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


class PortalAliasBadge(unittest.TestCase):
    def test_live_catalog_has_aliases_to_show(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any(m["is_alias"] is True for m in models))
        self.assertTrue(any(m["is_alias"] is True
                            for m in CATALOG["provider_models"]))

    def test_badge_only_for_stated_true(self):
        match = re.search(r"  function aliasBadges\(.*?\n  \}\n",
                          APP_JS, re.S)
        self.assertTrue(match)
        script = """
function el(tag, className, text) {
  return {tag: tag, className: className, text: text};
}
""" + match.group(0) + """
function show(obj) {
  return aliasBadges(obj).map(function (b) {
    return [b.className, b.text, b.title || null];
  });
}
console.log(JSON.stringify(show({is_alias: true})));
console.log(JSON.stringify(show({is_alias: false})));
console.log(JSON.stringify(show({is_alias: null})));
console.log(JSON.stringify(show({})));
console.log(JSON.stringify(show({is_alias: "true"})));
"""
        lines = _node(script).strip().splitlines()
        title = ("rolling alias: resolves to the newest upstream "
                 "build, not a pinned model")
        self.assertEqual(json.loads(lines[0]),
                         [["badge fact", "ROLLING ALIAS", title]])
        for line in lines[1:]:
            self.assertEqual(json.loads(line), [])

    def test_deal_join_and_both_surfaces_render(self):
        # Synthesized deals copy the flag; active feed deals join
        # the live catalog value (expired stays historical).
        self.assertIn("is_alias: m.is_alias", APP_JS)
        self.assertIn("d.is_alias = m.is_alias === true;", APP_JS)
        # Both surfaces render the badge (keyless via modelRow).
        self.assertIn("aliasBadges(deal)", APP_JS)
        self.assertIn("aliasBadges(model)", APP_JS)


if __name__ == "__main__":
    unittest.main()
