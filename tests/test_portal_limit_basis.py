"""Portal limit-basis visibility + enum audit (live audit 2026-12-27).

limits.limit_basis was stated non-unknown on 177 of 189 live catalog
models (both 65, credits 56, requests 37, tokens 19) yet rendered and
searched nowhere, and README never named the field. The numeric
badges alone hide it where it matters: 9 BazaarLink models badge only
RPM/RPD while basis=both states a token cap with unpublished
numbers, 5 Gemini models state basis=both with no numeric cap at
all, and 26 credit-basis models badge an RPM that reads like a
request quota. A stated basis now badges as itself on model rows and
deal cards, search carries it, unknown/absent/invalid renders
nothing, and audit_catalog/audit_feed reject out-of-enum
limit_basis/limit_source values the portal would silently drop.
"""
import copy
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from src import publishers

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())
FEED = json.loads((ROOT / "docs" / "feed.json").read_text())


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


class PortalLimitBasis(unittest.TestCase):
    def test_live_catalog_states_every_basis(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p.get("models", [])]
        bases = {(m.get("limits") or {}).get("limit_basis")
                 for m in models}
        # The badge is not decorative: every stated basis is live,
        # including basis=both beside request numbers only (a token
        # cap with unpublished numbers) and beside no numbers at all.
        self.assertTrue({"requests", "tokens", "both", "credits"}
                        <= bases)
        req = ("rpm", "rph", "rpd", "rpw", "rpmo")
        tok = ("tpm", "tpd", "tpw", "tpmo")
        self.assertTrue(any(
            (m.get("limits") or {}).get("limit_basis") == "both"
            and any(isinstance(m["limits"].get(k), (int, float))
                    for k in req)
            and not any(isinstance(m["limits"].get(k), (int, float))
                        for k in tok)
            for m in models))
        self.assertTrue(any(
            (d.get("limits") or {}).get("limit_basis") in
            ("requests", "tokens") for d in FEED["deals"]))

    def test_stated_basis_badges_unknown_and_invalid_do_not(self):
        script = (
            "function el(tag, cls, text) {"
            " return {tag: tag, className: cls, textContent: text}; }\n"
            "var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("limitSource")
            + _extract("limitBasis")
            + _extract("limitBasisBadges")
            + _extract("modelKeywords")
            + """
function badge(obj) {
  var b = limitBasisBadges(obj);
  return b.length ? [b[0].textContent, b[0].title] : null;
}
var both = {id: "m1", limits: {rpm: 10, rpd: 60,
  limit_basis: "both"}};
var credits = {id: "m2", limits: {rpm: 60,
  limit_basis: "credits"}};
var tokens = {id: "m3", limits: {grant_tokens_total: 500000,
  limit_basis: "tokens"}};
var requests = {id: "m4", limits: {rpm: 20, rpd: 50,
  limit_basis: "requests"}};
var unknown = {id: "m5", limits: {limit_basis: "unknown"}};
var absent = {id: "m6", limits: {rpm: 10}};
var invalid = {id: "m7", limits: {rpm: 10, limit_basis: "vibes"}};
function hit(q, model) {
  state.query = q; return queryMatches(modelKeywords(model));
}
var out = [
  badge(both), badge(credits), badge(tokens), badge(requests),
  badge(unknown), badge(absent), badge(invalid), badge({}),
  hit("limit basis both", both), hit("tokens", both),
  hit("credits", credits), hit("credits", requests),
  hit("limit basis", unknown)
];
console.log(JSON.stringify(out));
""")
        self.assertEqual(
            json.loads(_node(script)),
            [["LIMIT BASIS: REQUESTS + TOKENS",
              "quota is counted in both requests and tokens; "
              "a missing numeric cap is unpublished, not unlimited"],
             ["LIMIT BASIS: CREDITS",
              "quota is counted in credits, not requests or tokens"],
             ["LIMIT BASIS: TOKENS", "quota is counted in tokens"],
             ["LIMIT BASIS: REQUESTS",
              "quota is counted in requests"],
             None, None, None, None,
             True, True, True, False, False])

    def test_model_rows_and_deal_cards_badge_the_basis(self):
        self.assertIn("limitBasisBadges(model)", _extract("modelRow"))
        self.assertIn("limitBasisBadges(deal)", _extract("dealCard"))


class LimitEnumAudit(unittest.TestCase):
    def test_audit_rejects_out_of_enum_basis_and_source(self):
        catalog = copy.deepcopy(CATALOG)
        model = catalog["providers_catalog"][0]["models"][0]
        model["limits"]["limit_basis"] = "vibes"
        model["limits"]["limit_source"] = "guess"
        problems = publishers.audit_catalog(catalog)
        self.assertTrue(any("bad limits.limit_basis" in p
                            for p in problems), problems)
        self.assertTrue(any("bad limits.limit_source" in p
                            for p in problems), problems)

    def test_audit_feed_rejects_out_of_enum_basis_and_source(self):
        deals = copy.deepcopy(FEED["deals"])
        deals[0].setdefault("limits", {})["limit_basis"] = "vibes"
        deals[0]["limits"]["limit_source"] = "guess"
        problems = publishers.audit_feed(deals)
        self.assertTrue(any("bad limits.limit_basis" in p
                            for p in problems), problems)
        self.assertTrue(any("bad limits.limit_source" in p
                            for p in problems), problems)

    def test_live_catalog_and_feed_pass_the_enum_audit(self):
        self.assertFalse([p for p in publishers.audit_catalog(CATALOG)
                          if "limit_basis" in p
                          or "limit_source" in p])
        self.assertFalse([p for p in publishers.audit_feed(FEED["deals"])
                          if "limit_basis" in p
                          or "limit_source" in p])


if __name__ == "__main__":
    unittest.main()
