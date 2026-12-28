"""Portal identity-note visibility (live audit 2026-12-28).

identity_notes states why a model is suspect (16 of 188 live
catalog models carry one, every one identity=suspect, 5 of them
also on the keyless Kilo card) yet the only rendering was the
SUSPECT badge title -- hover text a phone reader never sees, so
the badge warned without saying whether the route echoed the
wrong model name, failed the canary, or failed the context
needle. The note now renders verbatim as a fact line on model
rows (provider + keyless, via modelRow) and deal cards (which
already join identity_notes from the live catalog model), only
when stated as a non-empty string; unstated renders nothing.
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


class PortalIdentityNotes(unittest.TestCase):
    def test_live_catalog_suspect_notes_exist_to_show(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        noted = [m for m in models if m.get("identity_notes")]
        # The gap is real only while stated notes publish.
        self.assertTrue(noted)
        for m in noted:
            self.assertIsInstance(m["identity_notes"], str)
            self.assertTrue(m["identity_notes"].strip())

    def test_lines_only_when_stated_non_empty(self):
        match = re.search(r"  function identityNoteLines\(.*?^  \}\n",
                          APP_JS, re.S | re.M)
        self.assertTrue(match)
        script = match.group(0) + """
console.log(JSON.stringify(identityNoteLines(
  {identity: "suspect",
   identity_notes: "canary answer missing '42'"})));
console.log(JSON.stringify(identityNoteLines(
  {identity_notes: "  needle test failed  "})));
console.log(JSON.stringify(identityNoteLines(
  {identity: "suspect", identity_notes: null})));
console.log(JSON.stringify(identityNoteLines(
  {identity_notes: ""})));
console.log(JSON.stringify(identityNoteLines(
  {identity_notes: "   "})));
console.log(JSON.stringify(identityNoteLines(
  {identity_notes: 42})));
console.log(JSON.stringify(identityNoteLines({})));
console.log(JSON.stringify(identityNoteLines(null)));
"""
        lines = _node(script).strip().splitlines()
        self.assertEqual(json.loads(lines[0]),
                         ["Identity note: canary answer missing '42'"])
        self.assertEqual(json.loads(lines[1]),
                         ["Identity note: needle test failed"])
        for line in lines[2:]:
            self.assertEqual(json.loads(line), [])

    def test_both_surfaces_render_identity_note_lines(self):
        # Deal cards and model rows (provider + keyless share
        # modelRow) both append the lines; buildDeals already joins
        # identity_notes onto active/synthesized deals.
        self.assertIn("appendIdentityNoteLines(card, deal);", APP_JS)
        self.assertIn("appendIdentityNoteLines(row, model);", APP_JS)
        self.assertIn("identity_notes: m.identity_notes,", APP_JS)
        self.assertIn("d.identity_notes = m.identity_notes || null;",
                      APP_JS)


if __name__ == "__main__":
    unittest.main()
