"""Portal limit-source visibility (live audit 2026-12-27).

limits.limit_source was stated on 176 of 187 live catalog models
(docs 126, reported 50, of which 44 carry numeric limits: AiHubMix
39, SambaNova 4, Atria's one-time grant) yet rendered and searched
nowhere: a reported cap sat beside docs-stated caps as an identical
RPM/RPD badge, so a reader could not tell docs-verified numbers
from reported ones. The portal now badges LIMIT SOURCE beside an
actual numeric limit or grant on model rows and deal cards, search
carries it, and a source over an all-null record (6 live models)
claims no number and renders nothing.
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
FEED = json.loads((ROOT / "docs" / "feed.json").read_text())

NUMERIC = ("rpm", "rph", "rpd", "rpw", "rpmo", "tpm", "tpd", "tpw",
           "tpmo", "concurrency", "grant_tokens_total")


def _numeric(limits):
    return any(isinstance((limits or {}).get(k), (int, float))
               for k in NUMERIC)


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


class PortalLimitSource(unittest.TestCase):
    def test_live_catalog_has_reported_numeric_limits(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p.get("models", [])]
        reported = [m for m in models
                    if (m.get("limits") or {}).get("limit_source")
                    == "reported" and _numeric(m.get("limits"))]
        docs = [m for m in models
                if (m.get("limits") or {}).get("limit_source") == "docs"
                and _numeric(m.get("limits"))]
        # The badge is not decorative: both sources carry numbers live.
        self.assertTrue(reported)
        self.assertTrue(docs)
        self.assertTrue(any(
            (d.get("limits") or {}).get("limit_source") == "reported"
            and _numeric(d.get("limits")) for d in FEED["deals"]))

    def test_limit_source_only_beside_a_number(self):
        script = (
            "function el(tag, cls, text) {"
            " return {tag: tag, className: cls, textContent: text}; }\n"
            "var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("limitSource")
            + _extract("limitBasis")
            + _extract("limitSourceBadges")
            + _extract("modelKeywords")
            + """
function badge(obj) {
  var b = limitSourceBadges(obj);
  return b.length ? [b[0].textContent, b[0].title] : null;
}
var reported = {id: "m1", limits: {rpm: 10, limit_source: "reported"}};
var docs = {id: "m2", limits: {rpd: 50, limit_source: "docs"}};
var grant = {id: "m3", limits: {grant_tokens_total: 100000000,
  limit_source: "reported"}};
var measured = {id: "m4", limits: {rpm: 5, limit_source: "measured"}};
var noNumber = {id: "m5", limits: {rpm: null,
  limit_source: "reported"}};
var noSource = {id: "m6", limits: {rpm: 10}};
var badSource = {id: "m7", limits: {rpm: 10, limit_source: "guess"}};
function hit(q, model) {
  state.query = q; return queryMatches(modelKeywords(model));
}
var out = [
  badge(reported), badge(docs), badge(grant), badge(measured),
  badge(noNumber), badge(noSource), badge(badSource), badge({}),
  hit("reported", reported), hit("reported", docs),
  hit("limits docs", docs), hit("limits", noNumber)
];
console.log(JSON.stringify(out));
""")
        self.assertEqual(
            json.loads(_node(script)),
            [["LIMIT SOURCE: REPORTED",
              "numeric limits reported, not docs-verified"],
             ["LIMIT SOURCE: DOCS",
              "numeric limits stated in the provider docs"],
             ["LIMIT SOURCE: REPORTED",
              "numeric limits reported, not docs-verified"],
             ["LIMIT SOURCE: MEASURED",
              "numeric limits measured from probe response headers"],
             None, None, None, None,
             True, False, True, False])

    def test_model_rows_and_deal_cards_badge_the_source(self):
        self.assertIn("limitSourceBadges(model)", _extract("modelRow"))
        self.assertIn("limitSourceBadges(deal)", _extract("dealCard"))


if __name__ == "__main__":
    unittest.main()
