"""Portal search coverage (2026-12-27).

Live audit: provider-model search covered only provider name/id +
model id, so stated facts the portal itself badges were
unsearchable -- "vision" matched 1 of 188 live models although 55
state supports_vision, "strong" matched 0 of 39 strong-tier models,
"tools" 0, and a spaced query ("gemma 4") matched nothing because
ids use dashes. Keyless and infra cards ignored the query entirely.
Haystacks now carry only stated fields (capability keywords only
when stated true), separators normalize on both sides, every query
token must match, and keyless/infra sections filter by the query.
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


class PortalSearch(unittest.TestCase):
    def test_live_catalog_states_searchable_facts(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        # The keywords are not decorative: stated vision/strong/tools
        # models exist live and were unreachable by search before.
        self.assertTrue(any(m.get("supports_vision") is True
                            for m in models))
        self.assertTrue(any(m.get("tier") == "strong" for m in models))
        self.assertTrue(any(m.get("supports_tools") is True
                            for m in models))
        self.assertTrue(CATALOG["keyless_endpoints"])
        self.assertTrue(CATALOG["infra_catalog"])

    def test_stated_keywords_and_token_matching(self):
        script = (
            "var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("limitSource")
            + _extract("limitBasis")
            + _extract("modelKeywords")
            + _extract("dealHaystack")
            + """
var vision = {id: "google/gemma-4-31b-it:free",
  canonical_id: "gemma-4-31b-it", role_hint: "vision",
  tier: "strong", identity: "verified",
  supports_vision: true, supports_tools: true, free: true};
var plain = {id: "x/plain-1", canonical_id: "plain-1",
  role_hint: "chat", tier: null, identity: "unknown",
  supports_vision: null, supports_tools: false, free: false};
function hit(q, hay) { state.query = q; return queryMatches(hay); }
var out = [
  hit("vision", modelKeywords(vision)),
  hit("strong", modelKeywords(vision)),
  hit("tools", modelKeywords(vision)),
  hit("gemma 4", modelKeywords(vision)),
  hit("gemma-4-31b", modelKeywords(vision)),
  hit("vision", modelKeywords(plain)),
  hit("tools", modelKeywords(plain)),
  hit("free", modelKeywords(plain)),
  hit("gemma vision", modelKeywords(vision)),
  hit("gemma plain", modelKeywords(vision)),
  hit("", modelKeywords(plain)),
  hit("routable", dealHaystack({provider: "openrouter",
    model_id: "gemma-4-31b-it", routable: true,
    supports_vision: true, tier: "strong"})),
  hit("vision", dealHaystack({provider: "byteplus",
    model_id: "m1", routable: false, supports_vision: null})),
];
console.log(JSON.stringify(out));
""")
        self.assertEqual(
            json.loads(_node(script)),
            [True, True, True, True, True, False, False, False,
             True, False, True, True, False])

    def test_keyless_and_infra_filter_by_query(self):
        # render() re-renders the static sections so a query change
        # reaches keyless/infra, and both hide when nothing matches.
        render = _extract("render")
        self.assertIn("renderStatic();", render)
        static = _extract("renderStatic")
        self.assertIn("queryMatches(hay)", static)
        self.assertIn("els.keylessSection.hidden = keylessShown === 0;",
                      static)
        self.assertIn("els.infraSection.hidden = infraShown === 0;",
                      static)


if __name__ == "__main__":
    unittest.main()
