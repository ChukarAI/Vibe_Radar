"""Portal fact-line search + tier condition on model rows (2026-12-29).

Live audit (34 providers / 186 models): the fact lines rendered
under a model row were absent from the search haystack --
"activation" / "console" / "new users" matched 0 of the 17
BytePlus models whose limit_note and tier condition state console
activation for new users, "pacific" 0 of the reset windows stating
it, "weighted" 0 of the apmix grant note, identity-note words 0
of 15 noted models, sibling ids 0 of 6. The tier condition also
rendered only on deal cards, while all 18 tier-carrying catalog
models list under provider cards, so the condition was invisible
where the model actually lists. Infra sleep/wake/spec lines and
keyless endpoint notes rendered but were unsearchable too.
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
    match = re.search(r"  function %s\(.*?^  \}\n" % name,
                      APP_JS, re.S | re.M)
    assert match, name
    return match.group(0)


class PortalFactLineSearch(unittest.TestCase):
    def test_live_catalog_states_the_fact_text(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any((m.get("limits") or {}).get("limit_note")
                            for m in models))
        self.assertTrue(any((m.get("limits") or {}).get("reset_window")
                            for m in models))
        self.assertTrue(any(m.get("identity_notes") for m in models))
        self.assertTrue(any(m.get("canonical_siblings")
                            for m in models))
        self.assertTrue(any(m.get("tiers") for m in models))
        self.assertTrue(any(e.get("sleep")
                            for e in CATALOG["infra_catalog"]))

    def test_model_keywords_carry_fact_text_stated_only(self):
        script = (
            "var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("limitSource")
            + _extract("limitBasis")
            + _extract("modelKeywords")
            + """
var rich = {id: "x/m1", identity: "suspect",
  identity_notes: "canary answer missing mars",
  canonical_siblings: ["vendor/m1-free"],
  also_on: ["Other Provider"],
  tiers: [{condition: "One-time grant (activation required)",
           notes: "new users"}],
  billing: {},
  limits: {limit_note: "weighted tokens, console activation",
           reset_window: "daily 00:00 Pacific"}};
var plain = {id: "x/m2", identity: "verified",
  identity_notes: null, canonical_siblings: [], tiers: [],
  billing: {}, limits: {limit_note: null, reset_window: null}};
var junk = {id: "x/m3", identity_notes: 42,
  canonical_siblings: [42, null], also_on: "nope",
  tiers: [null, {condition: 42, notes: null}, "nope"],
  billing: {}, limits: {limit_note: 42, reset_window: 42}};
function hit(q, hay) { state.query = q; return queryMatches(hay); }
var queries = ["activation", "console", "weighted", "pacific",
  "canary", "vendor/m1-free", "other provider", "new users",
  "one-time grant"];
queries.forEach(function (q) {
  console.log(JSON.stringify([q, hit(q, modelKeywords(rich)),
    hit(q, modelKeywords(plain)), hit(q, modelKeywords(junk))]));
});
""")
        lines = [json.loads(x)
                 for x in _node(script).strip().splitlines()]
        for query, rich_hit, plain_hit, junk_hit in lines:
            self.assertTrue(rich_hit, query)
            self.assertFalse(plain_hit, query)
            self.assertFalse(junk_hit, query)

    def test_tier_condition_renders_on_model_rows(self):
        # modelRow shares appendTierLines with dealCard; the helper
        # is the single rendering path for the tier condition.
        self.assertIn("appendTierLines(row, model);", APP_JS)
        self.assertIn("appendTierLines(card, deal);", APP_JS)
        script = (
            "var state = {query: ''};\n"
            + _extract("tierLines")
            + """
console.log(JSON.stringify(tierLines(
  {tiers: [{condition: "One-time 500K free tokens",
            credits_usd: null, rpm: null, rpd: null,
            notes: null}]})));
console.log(JSON.stringify(tierLines({tiers: []})));
console.log(JSON.stringify(tierLines({})));
""")
        lines = _node(script).strip().splitlines()
        self.assertEqual(json.loads(lines[0]),
                         ["One-time 500K free tokens"])
        self.assertEqual(json.loads(lines[1]), [])
        self.assertEqual(json.loads(lines[2]), [])

    def test_infra_and_keyless_haystacks_carry_rendered_text(self):
        self.assertIn('typeof e.sleep === "string"', APP_JS)
        self.assertIn('typeof e.wake === "string"', APP_JS)
        self.assertIn('" vcpu"', APP_JS)
        self.assertIn('" gb ram"', APP_JS)
        self.assertIn('" gb storage"', APP_JS)
        self.assertIn('typeof ep.notes === "string" ? ep.notes : ""',
                      APP_JS)


if __name__ == "__main__":
    unittest.main()
