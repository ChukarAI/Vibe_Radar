"""Portal trust-tier + label-phrase search (live audit 2026-12-29).

"tier a", "tier b" and "tier c" each matched 186 of 186 live
catalog models: the substring matcher read the single letter as
"appears anywhere", while the stated split is 108 tier-A models,
78 tier-B, 0 tier-C. The badge label words were equally
unsearchable -- "wire" 0 of 186, "role vision" 0 of 12, "role
code" 0 of 4, "identity verified" 0 of 46 (deep 0 of 19),
"limit source" 0 of 169, "same model also on" 0 of 72.

A single alphabetic query token now matches as a whole word
(single digits keep substring matching for spaced version
queries), label phrases collapse to one token on both sides so
loose AND tokens cannot cross-match fields ("identity verified"
would otherwise hit suspect models on live-verified providers),
and also_on is stamped onto provider/keyless models at load so
the provider section searches the names its rows render.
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


class PortalLabelPhraseSearch(unittest.TestCase):
    def test_live_catalog_states_the_searched_facts(self):
        providers = CATALOG["providers_catalog"]
        models = [m for p in providers for m in p["models"]]
        self.assertTrue(any(p["trust_tier"] == "A" for p in providers))
        self.assertTrue(any(p["trust_tier"] == "B" for p in providers))
        self.assertTrue(all(p.get("wire_format") for p in providers))
        self.assertTrue(any(m["role_hint"] == "vision" for m in models))
        self.assertTrue(any(m["role_hint"] == "code" for m in models))
        self.assertTrue(any(m["identity"] == "verified"
                            for m in models))
        self.assertTrue(any(m["identity"] == "suspect"
                            for m in models))

    def test_phrases_match_stated_values_only(self):
        script = (
            "var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("limitSource")
            + _extract("limitBasis")
            + _extract("fmtCtx")
            + _extract("modelKeywords")
            + _extract("wireLabel")
            + _extract("providerKeywords")
            + """
var tierA = {name: "Groq", provider_id: "groq",
  access_section: "truly_free", wire_format: "openai_compat",
  trust_tier: "A", verification_status: "live_probed",
  last_probe_outcome: "ok", requires_key: true, models: [{}]};
var tierB = {name: "Kilo", provider_id: "kilo",
  access_section: "truly_free", wire_format: "openai_compat",
  trust_tier: "B", verification_status: "live_probed",
  last_probe_outcome: "ok", requires_key: false, models: [{}]};
var bare = {name: "Bare", provider_id: "bare", models: []};
var deep = {id: "x/m1", canonical_id: "m1", role_hint: "vision",
  identity: "verified", identity_phase2_at: 123,
  supports_vision: true, billing: {},
  limits: {rpm: 20, limit_source: "docs"},
  also_on: ["Groq"]};
var suspect = {id: "x/m2", canonical_id: "m2", role_hint: "code",
  identity: "suspect", identity_phase2_at: null,
  supports_vision: true, billing: {}, limits: {}};
var plain = {id: "llama3-8b", canonical_id: "llama3-8b",
  role_hint: "chat", identity: "unknown", billing: {},
  limits: {}};
function hit(q, hay) { state.query = q; return queryMatches(hay); }
var out = [
  hit("tier a", providerKeywords(tierA)),
  hit("tier b", providerKeywords(tierA)),
  hit("tier a", providerKeywords(tierB)),
  hit("tier b", providerKeywords(tierB)),
  hit("tier c", providerKeywords(tierB)),
  hit("trust tier a", providerKeywords(tierA)),
  hit("tier a", providerKeywords(bare)),
  hit("wire", providerKeywords(tierA)),
  hit("wire openai", providerKeywords(tierA)),
  hit("wire", providerKeywords(bare)),
  hit("role vision", modelKeywords(deep)),
  hit("role code", modelKeywords(deep)),
  hit("role code", modelKeywords(suspect)),
  /* role code + supports_vision must not cross-match. */
  hit("role vision", modelKeywords(suspect)),
  hit("role vision", modelKeywords(plain)),
  hit("identity verified", modelKeywords(deep)),
  hit("identity verified deep", modelKeywords(deep)),
  hit("identity suspect", modelKeywords(suspect)),
  /* Suspect on a live-verified provider is not identity
     verified: the phrase is one token, not loose AND. */
  hit("identity verified",
      providerKeywords(tierB) + " " + modelKeywords(suspect)),
  hit("identity verified", modelKeywords(plain)),
  hit("limit source", modelKeywords(deep)),
  hit("limit source", modelKeywords(plain)),
  hit("same model also on", modelKeywords(deep)),
  hit("same model also on", modelKeywords(plain)),
  /* Spaced version query keeps working via digit substring. */
  hit("llama 3", modelKeywords(plain)),
  /* A lone letter is a word, not a substring. */
  hit("a", "banana"),
  hit("a", "tier a"),
];
console.log(JSON.stringify(out));
""")
        self.assertEqual(
            json.loads(_node(script)),
            [True, False, False, True, False, True, False,
             True, True, False,
             True, False, True, False, False,
             True, True, True, False, False,
             True, False,
             True, False,
             True,
             False, True])

    def test_also_on_stamped_at_load(self):
        # Provider and keyless rows render also_on names; the
        # search haystack reads model.also_on, so load must stamp
        # it on both sections like chain_position.
        self.assertEqual(
            APP_JS.count("m.also_on = alsoOnNames("), 2)


if __name__ == "__main__":
    unittest.main()
