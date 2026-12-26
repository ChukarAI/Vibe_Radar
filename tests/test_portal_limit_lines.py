"""Portal limit note / reset window visibility (2026-12-26).

Live audit: limits.limit_note is stated on 33 of 191 catalog
models and limits.reset_window on 115, yet the portal rendered
neither -- numeric limit badges alone hid that a grant is
one-time with console activation required, that a cap is per-IP
anonymous with the signed-in number unpublished, or when a daily
quota resets. Both render verbatim as fact lines on model rows
(provider + keyless, via modelRow) and deal cards, only when
stated as a non-empty string; unstated renders nothing.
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


class PortalLimitLines(unittest.TestCase):
    def test_live_catalog_has_stated_notes_and_resets_to_show(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any((m.get("limits") or {}).get("limit_note")
                            for m in models))
        self.assertTrue(any((m.get("limits") or {}).get("reset_window")
                            for m in models))

    def test_lines_only_when_stated_non_empty(self):
        match = re.search(r"  function limitLines\(.*?^  \}\n",
                          APP_JS, re.S | re.M)
        self.assertTrue(match)
        script = match.group(0) + """
function show(obj) { return limitLines(obj); }
console.log(JSON.stringify(show({limits: {
  reset_window: "daily 00:00 UTC",
  limit_note: "one-time grant; activation required"}})));
console.log(JSON.stringify(show({limits: {reset_window: "hourly"}})));
console.log(JSON.stringify(show({limits: {limit_note: "  shared pool  "}})));
console.log(JSON.stringify(show({limits: {}})));
console.log(JSON.stringify(show({limits: {
  reset_window: null, limit_note: ""}})));
console.log(JSON.stringify(show({limits: {
  reset_window: "   ", limit_note: 42}})));
console.log(JSON.stringify(show({})));
console.log(JSON.stringify(show(null)));
"""
        lines = _node(script).strip().splitlines()
        self.assertEqual(json.loads(lines[0]), [
            "Reset window: daily 00:00 UTC",
            "Limit note: one-time grant; activation required"])
        self.assertEqual(json.loads(lines[1]),
                         ["Reset window: hourly"])
        self.assertEqual(json.loads(lines[2]),
                         ["Limit note: shared pool"])
        for line in lines[3:]:
            self.assertEqual(json.loads(line), [])

    def test_both_surfaces_render_limit_lines(self):
        # Deal cards and model rows (provider + keyless share
        # modelRow) both append the lines.
        self.assertIn("appendLimitLines(card, deal);", APP_JS)
        self.assertIn("appendLimitLines(row, model);", APP_JS)


if __name__ == "__main__":
    unittest.main()
