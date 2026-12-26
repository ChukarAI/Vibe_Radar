"""Portal identity depth visibility (2026-12-26).

Live audit: 47 of 191 catalog models are identity verified, but
only 17 carry identity_phase2_at (a conclusive Phase 2
canary/needle check); the other 30 are verified on the Phase 1
echo alone, which a substituting gateway can fake by echoing the
requested name, and all 10 provider_models are echo-only. Every
one rendered the same IDENTITY VERIFIED badge, and deal cards
rendered no identity at all. The badge now states DEEP vs ECHO
(Phase 2 date / echo caveat in the title), suspect carries its
Phase 2 date beside the notes, and deal cards join the live
identity verdict in buildDeals (expired stays historical).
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


class PortalIdentityDepth(unittest.TestCase):
    def test_live_catalog_states_the_depth_split(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        verified = [m for m in models if m.get("identity") == "verified"]
        self.assertTrue(verified)
        # Both depths exist live, so neither label is decorative.
        self.assertTrue(any(m.get("identity_phase2_at")
                            for m in verified))
        self.assertTrue(any(not m.get("identity_phase2_at")
                            for m in verified))
        for m in CATALOG["provider_models"]:
            self.assertIn("identity", m)
            self.assertIn("identity_phase2_at", m)

    def test_badge_states_depth(self):
        script = ("""
function el(tag, cls, text) {
  return {tag: tag, className: cls, textContent: text, title: ""};
}
""" + _extract("identityBadge") + """
function show(b) { return [b.className, b.textContent, b.title]; }
console.log(JSON.stringify(show(identityBadge(
  {identity: "verified", identity_phase2_at: 1798000000}))));
console.log(JSON.stringify(show(identityBadge(
  {identity: "verified", identity_phase2_at: null}))));
console.log(JSON.stringify(show(identityBadge(
  {identity: "verified"}))));
console.log(JSON.stringify(show(identityBadge(
  {identity: "verified", identity_phase2_at: "soon"}))));
console.log(JSON.stringify(show(identityBadge(
  {identity: "suspect", identity_notes: "echo mismatch",
   identity_phase2_at: 1798000000}))));
console.log(JSON.stringify(show(identityBadge(
  {identity: "suspect"}))));
console.log(JSON.stringify(show(identityBadge(
  {identity: "unknown"}))));
console.log(JSON.stringify(show(identityBadge({}))));
""")
        lines = _node(script).strip().splitlines()
        deep = json.loads(lines[0])
        self.assertEqual(deep[0], "badge identity-verified")
        self.assertEqual(deep[1], "IDENTITY VERIFIED \u00b7 DEEP")
        self.assertTrue(deep[2].startswith(
            "Phase 2 canary/needle identity check passed 20"))
        for line in lines[1:4]:
            echo = json.loads(line)
            self.assertEqual(echo[1], "IDENTITY VERIFIED \u00b7 ECHO")
            self.assertIn("no conclusive Phase 2", echo[2])
        suspect = json.loads(lines[4])
        self.assertEqual(suspect[1], "SUSPECT")
        self.assertIn("echo mismatch", suspect[2])
        self.assertIn("Phase 2 check 20", suspect[2])
        self.assertEqual(json.loads(lines[5])[2], "")
        self.assertEqual(json.loads(lines[6])[1], "UNCHECKED")
        self.assertEqual(json.loads(lines[7])[1], "UNCHECKED")

    def test_deal_join_and_all_surfaces_render(self):
        # Synthesized deals copy it, active feed deals join the live
        # catalog verdict (expired stays historical: the join is
        # inside the active-only branches), non-OpenRouter deals
        # resolve through their own provider entry.
        self.assertIn("identity: m.identity,", APP_JS)
        self.assertIn("identity_phase2_at: m.identity_phase2_at,",
                      APP_JS)
        self.assertIn("d.identity = m.identity || null;", APP_JS)
        self.assertIn("d.identity = own.identity;", APP_JS)
        # Deal cards badge identity only when stated; model rows
        # (provider + keyless) already render identityBadge.
        self.assertIn("(deal.identity ? [identityBadge(deal)] : [])",
                      APP_JS)
        self.assertIn("badges.appendChild(identityBadge(model));",
                      APP_JS)


if __name__ == "__main__":
    unittest.main()
