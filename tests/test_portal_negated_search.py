"""Portal negated-phrase search (live audit 2026-12-29).

Negated badge phrases inverted instead of matching: on the live
186-model catalog "no card" matched 45 models of which 44 state
card required or say nothing (1 of the 89 stated no-card),
"no deposit" 44 vs 0 of 89, "no tools" 52 vs 0 of 29,
"no vision" 46 vs 0 of 64 -- the loose "no" substring plus the
positive keyword only the true side emits. "card required"
matched 45 vs 6 stated, "free tier" all 186 vs 132,
"free credits" 80 vs 54.

Label phrases now collapse to one token on both sides, negated
ones to a digit-broken token (noc4rd, not00ls, ...) so the
joined form never contains the positive word and a plain
"tools" search stays true-only. Infra negations (NO KYC /
NO PHONE / NON-COMMERCIAL) collapse the same way.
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


def _harness():
    return ("var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("limitSource")
            + _extract("limitBasis")
            + _extract("fmtCtx")
            + _extract("modelKeywords")
            + _extract("wireLabel")
            + _extract("providerKeywords")
            + _extract("infraKeywords"))


class PortalNegatedSearch(unittest.TestCase):
    def test_live_catalog_states_the_searched_facts(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any(
            (m.get("billing") or {}).get("requires_card") is False
            for m in models))
        self.assertTrue(any(m.get("supports_tools") is False
                            for m in models))
        self.assertTrue(any(m.get("supports_vision") is False
                            for m in models))
        self.assertTrue(any(e.get("kyc") is False
                            for e in CATALOG["infra_catalog"]))

    def test_phrases_match_stated_values_only(self):
        script = _harness() + """
var noCard = {id: "a", supports_tools: false, supports_vision: false,
  billing: {offer_type: "free_tier", requires_card: false,
            requires_deposit: false}};
var cardReq = {id: "b", supports_tools: true, supports_vision: true,
  billing: {offer_type: "free_credits", requires_card: true,
            requires_deposit: true}};
var unstated = {id: "c", billing: {}};
var models = [noCard, cardReq, unstated];
function hits(q) {
  state.query = q;
  return models.filter(function (m) {
    return queryMatches(modelKeywords(m));
  }).map(function (m) { return m.id; }).join(",");
}
console.log([
  hits("no card"), hits("no deposit"), hits("no tools"),
  hits("no vision"), hits("card required"),
  hits("deposit required"), hits("free tier"),
  hits("free credits"), hits("tools"), hits("vision")
].join(" | "));
var infra = [
  {id: "x", card: false, kyc: false, phone: false,
   commercial: false, viable: true},
  {id: "y", card: null, kyc: null, phone: null,
   commercial: true, viable: null}];
function ihits(q) {
  state.query = q;
  return infra.filter(function (e) {
    return queryMatches(infraKeywords(e));
  }).map(function (e) { return e.id; }).join(",");
}
console.log([
  ihits("no card"), ihits("no kyc"), ihits("no phone"),
  ihits("non commercial"), ihits("commercial ok"), ihits("kyc")
].join(" | "));
"""
        out = _node(script).strip().splitlines()
        self.assertEqual(
            out[0],
            "a | a | a | a | b | b | a | b | b | b")
        self.assertEqual(out[1], "x | x | x | x | y | x")

    def test_live_catalog_phrase_counts_are_exact(self):
        # Every phrase must match exactly the models stating it,
        # recomputed from the shipped catalog so a future sweep
        # cannot silently re-invert a negated search.
        script = _harness() + """
var fs = require("fs");
var cat = JSON.parse(fs.readFileSync(
  %s, "utf8"));
var rows = [];
cat.providers_catalog.forEach(function (p) {
  p.models.forEach(function (m) {
    rows.push({p: p, m: m,
      hay: providerKeywords(p) + " " + modelKeywords(m)});
  });
});
function exact(q, pred) {
  state.query = q;
  var matched = rows.filter(function (r) {
    return queryMatches(r.hay);
  });
  var truth = rows.filter(pred);
  var tp = matched.filter(pred).length;
  return q + ":" + matched.length + "/" + truth.length
    + "/" + (matched.length - tp) + "/" + (truth.length - tp);
}
console.log([
  exact("no card", function (r) {
    return r.m.billing && r.m.billing.requires_card === false; }),
  exact("no deposit", function (r) {
    return r.m.billing && r.m.billing.requires_deposit === false; }),
  exact("no tools", function (r) {
    return r.m.supports_tools === false; }),
  exact("no vision", function (r) {
    return r.m.supports_vision === false; }),
  exact("card required", function (r) {
    return r.m.billing && r.m.billing.requires_card === true; }),
  exact("deposit required", function (r) {
    return r.m.billing && (r.m.billing.requires_deposit === true
      || typeof r.m.billing.deposit_amount_usd === "number"); }),
  exact("free tier", function (r) {
    return r.m.billing && r.m.billing.offer_type === "free_tier"; }),
  exact("free credits", function (r) {
    return r.m.billing
      && r.m.billing.offer_type === "free_credits"; }),
  exact("tools", function (r) {
    return r.m.supports_tools === true; })
].join("|"));
""" % json.dumps(str(ROOT / "docs" / "catalog.json"))
        for token in _node(script).strip().split("|"):
            query, counts = token.rsplit(":", 1)
            matched, truth, false_pos, missed = (
                int(x) for x in counts.split("/"))
            self.assertEqual(false_pos, 0, query)
            self.assertEqual(missed, 0, query)
            self.assertEqual(matched, truth, query)


if __name__ == "__main__":
    unittest.main()
