"""Portal role visibility + CODE quick filter (2026-12-26).

Live audit: role_hint is stated on all 191 catalog models
(175 chat / 12 vision / 4 code) yet the portal rendered it nowhere
and no quick filter could find the code models -- the CODING
rating covers only 1 of the 4. Non-chat roles badge as themselves
(chat is the default, silent; unknown/absent renders nothing),
deal cards join role_hint from the live catalog model in
buildDeals (feed deals carry no role), and a CODE quick chip
filters deals and provider models by role_hint == "code".
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
INDEX = (ROOT / "docs" / "index.html").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())


def _node(script):
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node not available to run the portal JS")
    return subprocess.run([node, "-e", script], capture_output=True,
                          text=True, check=True).stdout


class PortalRoleVisibility(unittest.TestCase):
    def test_live_catalog_has_non_chat_roles_to_show(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any(m["role_hint"] == "code" for m in models))
        self.assertTrue(any(m["role_hint"] == "vision" for m in models))

    def test_badge_only_for_non_chat_roles(self):
        match = re.search(r"  function roleBadges\(.*?\n  \}\n",
                          APP_JS, re.S)
        self.assertTrue(match)
        script = """
function el(tag, className, text) {
  return {tag: tag, className: className, text: text};
}
""" + match.group(0) + """
function show(obj) {
  return roleBadges(obj).map(function (b) {
    return [b.className, b.text, b.title || null];
  });
}
console.log(JSON.stringify(show({role_hint: "code"})));
console.log(JSON.stringify(show({role_hint: "vision"})));
console.log(JSON.stringify(show({role_hint: "chat"})));
console.log(JSON.stringify(show({role_hint: null})));
console.log(JSON.stringify(show({})));
console.log(JSON.stringify(show({role_hint: "embedding"})));
"""
        lines = _node(script).strip().splitlines()
        title = "primary role derived from the model id"
        self.assertEqual(json.loads(lines[0]),
                         [["badge fact", "ROLE: CODE", title]])
        self.assertEqual(json.loads(lines[1]),
                         [["badge fact", "ROLE: VISION", title]])
        for line in lines[2:]:
            self.assertEqual(json.loads(line), [])

    def test_code_quick_filter_and_deal_join(self):
        self.assertIn('data-quick="code"', INDEX)
        self.assertIn('case "code": return deal.role_hint === "code";',
                      APP_JS)
        self.assertIn('case "code": return model.role_hint === "code";',
                      APP_JS)
        # Synthesized deals copy the field; active feed deals join
        # the live catalog value (expired stays historical).
        self.assertIn("role_hint: m.role_hint", APP_JS)
        self.assertIn("d.role_hint = m.role_hint || null;", APP_JS)
        # Both surfaces render the badge.
        self.assertIn("roleBadges(deal)", APP_JS)
        self.assertIn("roleBadges(model)", APP_JS)


if __name__ == "__main__":
    unittest.main()
