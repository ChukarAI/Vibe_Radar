"""Portal infra-card honesty (24 Dec 2026).

Live audit: infraCard rendered every infra_catalog entry identically
-- the viable verdict and the research notes never reached the page.
6 of 19 entries are conditional (viable=null: Altare at rank 2 with a
mobile-number gate reported and partial outages, alwaysdata which
"cannot run services", e2b with a possible $5 card-verification ask)
and 17 of 19 carry caveat notes (serv00 ToS scope may kill agent
workloads, pythonanywhere outbound allowlist only), yet a conditional
entry showed the same badges and GET ACCESS link as a viable one.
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


def extract(name):
    match = re.search(rf"  function {name}\(.*?\n  \}}\n", APP_JS, re.S)
    assert match, f"{name} not found in app.js"
    return match.group(0)


class PortalInfraHonesty(unittest.TestCase):
    def test_catalog_has_conditional_entries_and_notes(self):
        infra = CATALOG["infra_catalog"]
        self.assertTrue(any(e["viable"] is None for e in infra),
                        "conditional entries exist to label")
        self.assertTrue(any(e.get("notes") for e in infra),
                        "caveat notes exist to render")

    def test_card_renders_viable_verdict_and_notes(self):
        self.assertIn("entry.viable === true", APP_JS)
        self.assertIn('"CONDITIONAL"', APP_JS)
        self.assertIn("entry.notes", APP_JS)

    def test_rendered_card_text(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available to run the portal JS")
        script = """
global.document = { createElement: function (tag) {
  return { tag: tag, className: "", textContent: "", children: [],
           appendChild: function (c) { this.children.push(c); } };
} };
""" + extract("el") + extract("safeUrl") + extract("infraCard") + """
function text(node) {
  return [node.textContent].concat(node.children.map(text)).join(" | ");
}
var viable = { name: "ViableHost", rank: 1, category: "host", viable: true,
               card: false, kyc: false, notes: "Real Linux VM.",
               claim_url: "https://example.com" };
var conditional = { name: "CondHost", rank: 2, category: "host", viable: null,
                    card: false, kyc: false,
                    notes: "Cannot run services.",
                    claim_url: "https://example.com" };
console.log(text(infraCard(viable)));
console.log(text(infraCard(conditional)));
"""
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, check=True).stdout.splitlines()
        self.assertIn("VIABLE", out[0])
        self.assertNotIn("CONDITIONAL", out[0])
        self.assertIn("Real Linux VM.", out[0])
        self.assertIn("CONDITIONAL", out[1])
        self.assertIn("Cannot run services.", out[1])


if __name__ == "__main__":
    unittest.main()
