"""Portal badge search round 2 (live audit 2026-12-28).

Round 1 covered the quality/probe badges, but the plain fact
badges were still unsearchable on the live catalog (34 providers /
187 models): "unchecked" matched 0 of 125 identity-unknown models
(keyword was the raw enum, badge says UNCHECKED), "ctx"/"context"
0 of 142 stated contexts, "rpm" 0 of 113 and "rpd" 0 of 74
numeric caps, "reset" 0 of 112 reset windows, "success" 0 of 64
success rates, "rolling" 0 of 3 rolling aliases; on providers
"live verified" matched 0 of 15 LIVE VERIFIED cards and "quota"
0 of 5 credits_only (CREDITS / QUOTA badge). Haystacks now carry
those badge words for stated values only, mirroring the badge
conditions; negated badges stay unkeyworded (substring matcher
cannot express negation).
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


class PortalBadgeSearchRound2(unittest.TestCase):
    def test_live_catalog_states_the_searched_facts(self):
        providers = CATALOG["providers_catalog"]
        models = [m for p in providers for m in p["models"]]
        self.assertTrue(any(m.get("identity") == "unknown"
                            for m in models))
        self.assertTrue(any((m.get("context_length") or 0) > 0
                            for m in models))
        self.assertTrue(any(isinstance(
            (m.get("limits") or {}).get("rpm"), (int, float))
            for m in models))
        self.assertTrue(any((m.get("limits") or {}).get("reset_window")
                            for m in models))
        self.assertTrue(any(m.get("success_rate") is not None
                            for m in models))
        self.assertTrue(any(m.get("is_alias") is True for m in models))
        self.assertTrue(any(
            p["verification_status"] == "live_probed"
            and p.get("last_probe_outcome") == "ok" for p in providers))
        self.assertTrue(any(p["access_section"] == "credits_only"
                            for p in providers))

    def test_model_keywords_stated_only(self):
        script = (
            "var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("limitSource")
            + _extract("limitBasis")
            + _extract("fmtCtx")
            + _extract("modelKeywords")
            + """
var rich = {id: "x/m1", identity: "unknown", context_length: 262144,
  is_alias: true, success_rate: 0.75, probe_total: 4,
  billing: {requires_card: true, requires_deposit: true},
  limits: {rpm: 20, rpd: 50, reset_window: "daily UTC"}};
var plain = {id: "x/m2", identity: "verified", context_length: 0,
  is_alias: false, success_rate: null, probe_total: 0,
  billing: {requires_card: false, requires_deposit: false},
  limits: {rpm: null, rpd: null, reset_window: null}};
var bareRate = {id: "x/m3", identity: "suspect",
  success_rate: 0.5, probe_total: 0, billing: {}, limits: {}};
function hit(q, hay) { state.query = q; return queryMatches(hay); }
var queries = ["unchecked", "ctx", "context", "rolling alias",
  "rpm", "rpd", "reset window", "success rate", "card required",
  "deposit required", "tpm", "concurrency"];
queries.forEach(function (q) {
  console.log(JSON.stringify([q, hit(q, modelKeywords(rich)),
    hit(q, modelKeywords(plain))]));
});
console.log(JSON.stringify(["bare success",
  hit("success", modelKeywords(bareRate))]));
""")
        lines = [json.loads(x)
                 for x in _node(script).strip().splitlines()]
        expected = {
            "unchecked": [True, False], "ctx": [True, False],
            "context": [True, False], "rolling alias": [True, False],
            "rpm": [True, False], "rpd": [True, False],
            "reset window": [True, False],
            "success rate": [True, False],
            "card required": [True, False],
            "deposit required": [True, False],
            "tpm": [False, False], "concurrency": [False, False],
        }
        for query, rich_hit, plain_hit in lines[:-1]:
            self.assertEqual([rich_hit, plain_hit], expected[query],
                             query)
        # A bare rate without probe counters badges nothing, so it
        # must not be searchable as a success rate either.
        self.assertEqual(lines[-1], ["bare success", False])

    def test_provider_keywords_mirror_badge(self):
        script = (
            "var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("wireLabel")
            + _extract("providerKeywords")
            + """
var liveOk = {name: "A", provider_id: "a",
  verification_status: "live_probed", last_probe_outcome: "ok",
  access_section: "truly_free", models: [{id: "m"}]};
var liveNoOutcome = {name: "B", provider_id: "b",
  verification_status: "live_probed", last_probe_outcome: null,
  access_section: "credits_only", models: [{id: "m"}]};
var liveAuth = {name: "C", provider_id: "c",
  verification_status: "live_probed", last_probe_outcome: "auth",
  access_section: "truly_free", models: [{id: "m"}]};
var liveEmpty = {name: "D", provider_id: "d",
  verification_status: "live_probed", last_probe_outcome: null,
  access_section: "truly_free", models: []};
var listed = {name: "E", provider_id: "e",
  verification_status: "catalog_listed", last_probe_outcome: null,
  access_section: "credits_only", models: [{id: "m"}]};
function hit(q, hay) { state.query = q; return queryMatches(hay); }
[liveOk, liveNoOutcome, liveAuth, liveEmpty, listed]
  .forEach(function (p) {
    console.log(JSON.stringify([
      hit("live verified", providerKeywords(p)),
      hit("quota", providerKeywords(p))]));
  });
""")
        lines = [json.loads(x)
                 for x in _node(script).strip().splitlines()]
        self.assertEqual(lines, [
            [True, False], [True, True], [False, False],
            [False, False], [False, True]])


if __name__ == "__main__":
    unittest.main()
