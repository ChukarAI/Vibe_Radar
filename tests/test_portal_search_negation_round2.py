"""Portal search negation round 2 + infra rendered lines
(live audit 2026-12-30).

Plain "checked" matched all 125 identity-unknown models -- a
substring of the UNCHECKED badge token, none of them
identity-checked -- and plain "verified" matched all 19 infra
entries, every one RESEARCHED / UNVERIFIED. "delisted" matched
0 of the 4 NOT LISTED UPSTREAM models and "not listed" 6 (2
extra from notes). The infra section title "free infra" matched
0 of 19, and rendered runtime lines were unsearchable: "wakes
by" 0 of 12, "recurring allowance" 0 of 17, "max session" 1 of
2, the CHECKED date line 1 of 19 with the date itself 0.

Negated badge words now collapse to digit-broken tokens
(unch3cked, unv3rified) like the no-* phrases, the delisted
badge phrase collapses to one token, and infraKeywords mirrors
the infraCard rendered lines exactly, stated values only.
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


class PortalSearchNegationRound2(unittest.TestCase):
    def test_live_catalog_states_the_searched_facts(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any(m.get("identity") == "unknown"
                            for m in models))
        self.assertTrue(any(m.get("upstream_listed") is False
                            for m in models))
        self.assertTrue(any(
            e.get("verification") == "researched_unverified"
            for e in CATALOG["infra_catalog"]))
        self.assertTrue(any(e.get("wake_mechanism")
                            for e in CATALOG["infra_catalog"]))

    def test_synthetic_negations_do_not_invert(self):
        script = _harness() + """
var unknown = {id: "a", identity: "unknown", billing: {}};
var verified = {id: "b", identity: "verified", billing: {}};
var delisted = {id: "c", identity: "unknown", billing: {},
  upstream_listed: false};
var listed = {id: "d", identity: "unknown", billing: {},
  upstream_listed: true};
var models = [unknown, verified, delisted, listed];
function hits(q) {
  state.query = q;
  return models.filter(function (m) {
    return queryMatches(modelKeywords(m));
  }).map(function (m) { return m.id; }).join(",");
}
console.log([
  hits("unchecked"), hits("checked"), hits("delisted"),
  hits("not listed"), hits("not listed upstream")
].join(" | "));
var infra = [
  {id: "x", verification: "researched_unverified", viable: true,
   wake_mechanism: "api_resume", quota_kind: "recurring",
   max_session_minutes: 60, checked_at: "2026-12-18",
   sanctions_clause: true},
  {id: "y", verification: "deploy_verified", viable: null,
   quota_kind: "one_time"}];
function ihits(q) {
  state.query = q;
  return infra.filter(function (e) {
    return queryMatches(infraKeywords(e));
  }).map(function (e) { return e.id; }).join(",");
}
console.log([
  ihits("unverified"), ihits("verified"), ihits("free infra"),
  ihits("wakes by"), ihits("recurring allowance"),
  ihits("one-time credit"), ihits("max session"),
  ihits("checked"), ihits("2026-12-18"),
  ihits("check your own country")
].join(" | "));
"""
        out = _node(script).strip().splitlines()
        self.assertEqual(out[0], "a,c,d |  | c | c | c")
        self.assertEqual(
            out[1],
            "x | y | x,y | x | x | y | x | x | x | x")

    def test_live_catalog_counts_are_exact(self):
        # Recomputed from the shipped catalog so a future sweep
        # cannot silently re-invert these searches. Notes text
        # stays searchable verbatim, so plain "verified" over
        # infra is only bounded (notes words), not exact.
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
function iexact(q, pred) {
  state.query = q;
  var matched = cat.infra_catalog.filter(function (e) {
    return queryMatches(infraKeywords(e));
  });
  var truth = cat.infra_catalog.filter(pred);
  var tp = matched.filter(pred).length;
  return q + ":" + matched.length + "/" + truth.length
    + "/" + (matched.length - tp) + "/" + (truth.length - tp);
}
console.log([
  exact("unchecked", function (r) {
    return r.m.identity === "unknown"; }),
  exact("delisted", function (r) {
    return r.m.upstream_listed === false; }),
  exact("not listed", function (r) {
    return r.m.upstream_listed === false; }),
  exact("not listed upstream", function (r) {
    return r.m.upstream_listed === false; }),
  iexact("unverified", function (e) {
    return e.verification === "researched_unverified"; }),
  iexact("free infra", function (e) { return true; }),
  iexact("wakes by", function (e) {
    return typeof e.wake_mechanism === "string"
      && !!e.wake_mechanism; }),
  iexact("recurring allowance", function (e) {
    return e.quota_kind === "recurring"; }),
  iexact("max session", function (e) {
    return typeof e.max_session_minutes === "number"
      && e.max_session_minutes > 0; }),
  iexact("checked", function (e) {
    return typeof e.checked_at === "string" && !!e.checked_at; }),
  iexact("check your own country", function (e) {
    return e.sanctions_clause === true; })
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
