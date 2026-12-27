"""Portal badge search coverage (live audit 2026-12-27).

The portal badges stated facts search could not find: "webdev"
matched 0 of 72 models carrying a webdev_rating, "p50"/"latency"
0 of 63 measured, "probe" 0 of 65 health-stamped, "not listed
upstream" 0 of 4 delisted fixed ids, "grant" 0 of 19 one-time
grants; on providers "stale" matched 0 of 1 stale, "tier a" 0 of
14, "key required" 0 of 31, "probe auth" 0 of 3. Haystacks now
carry the badge words for stated values only. The same audit found
providerCard defaulting an unstated trust_tier to an invented
"TIER B" badge and any truthy requires_key to KEY REQUIRED; both
badges now render stated values only, and audit_catalog rejects a
present-but-invalid trust_tier/requires_key (absent stays the
strip/fixture shape, write_catalog always stamps both).
"""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import publishers  # noqa: E402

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


class PortalBadgeSearch(unittest.TestCase):
    def test_live_catalog_states_the_badged_facts(self):
        providers = CATALOG["providers_catalog"]
        models = [m for p in providers for m in p["models"]]
        # The keywords are not decorative: every searched fact is
        # stated live and was unreachable by search before.
        self.assertTrue(any(m.get("webdev_rating") for m in models))
        self.assertTrue(any(m.get("coding_rating") for m in models))
        self.assertTrue(any(m.get("latency_p50_ms") for m in models))
        self.assertTrue(any(m.get("last_probe_outcome")
                            for m in models))
        self.assertTrue(any(m.get("upstream_listed") is False
                            for m in models))
        self.assertTrue(any(
            (m.get("limits") or {}).get("grant_tokens_total")
            for m in models))
        self.assertTrue(any(p["verification_status"] == "stale"
                            for p in providers))
        self.assertTrue(any(p["trust_tier"] == "A"
                            for p in providers))
        self.assertTrue(any(p["requires_key"] is True
                            for p in providers))
        self.assertTrue(any(p["requires_key"] is False
                            for p in providers))

    def test_model_badge_keywords_stated_only(self):
        script = (
            "var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("limitSource")
            + _extract("limitBasis")
            + _extract("modelKeywords")
            + """
var rich = {id: "x/m1", canonical_id: "m1", role_hint: "chat",
  tier: "standard", identity: "verified", identity_phase2_at: 123,
  supports_vision: true, supports_tools: true, free: false,
  is_alias: false, billing: {offer_type: "free_credits"},
  coding_rating: 1400, webdev_rating: 1350, latency_p50_ms: 300,
  probe_total: 4, last_probe_outcome: "ok",
  upstream_listed: false, limits: {grant_tokens_total: 500000}};
var plain = {id: "x/m2", canonical_id: "m2", role_hint: "chat",
  tier: null, identity: "unknown", identity_phase2_at: null,
  supports_vision: null, supports_tools: false, free: true,
  is_alias: false, billing: {offer_type: "free_tier"},
  coding_rating: null, webdev_rating: null, latency_p50_ms: null,
  probe_total: 0, last_probe_outcome: null,
  upstream_listed: null, limits: {grant_tokens_total: null}};
var echo = {id: "x/m3", identity: "verified",
  identity_phase2_at: null};
function hit(q, hay) { state.query = q; return queryMatches(hay); }
var out = [
  hit("webdev", modelKeywords(rich)),
  hit("coding", modelKeywords(rich)),
  hit("p50", modelKeywords(rich)),
  hit("latency", modelKeywords(rich)),
  hit("probe ok", modelKeywords(rich)),
  hit("not listed upstream", modelKeywords(rich)),
  hit("grant", modelKeywords(rich)),
  hit("one time", modelKeywords(rich)),
  hit("free credits", modelKeywords(rich)),
  hit("deep", modelKeywords(rich)),
  hit("echo", modelKeywords(rich)),
  hit("echo", modelKeywords(echo)),
  hit("deep", modelKeywords(echo)),
  hit("webdev", modelKeywords(plain)),
  hit("coding", modelKeywords(plain)),
  hit("p50", modelKeywords(plain)),
  hit("probe", modelKeywords(plain)),
  hit("not listed upstream", modelKeywords(plain)),
  hit("grant", modelKeywords(plain)),
  hit("free credits", modelKeywords(plain)),
  hit("free tier", modelKeywords(plain)),
];
console.log(JSON.stringify(out));
""")
        self.assertEqual(
            json.loads(_node(script)),
            [True] * 10 + [False, True, False]
            + [False] * 7 + [True])

    def test_provider_badge_keywords_stated_only(self):
        script = (
            "var state = {query: ''};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("wireLabel")
            + _extract("providerKeywords")
            + """
var stale = {name: "TokenRouter", provider_id: "tokenrouter",
  access_section: "truly_free", wire_format: "openai_compat",
  trust_tier: "C", verification_status: "stale",
  last_probe_outcome: "auth", requires_key: true};
var keyless = {name: "Kilo", provider_id: "kilo",
  access_section: "truly_free", wire_format: "openai_compat",
  trust_tier: "A", verification_status: "live_probed",
  last_probe_outcome: "ok", requires_key: false};
var bare = {name: "Bare", provider_id: "bare"};
function hit(q, hay) { state.query = q; return queryMatches(hay); }
var out = [
  hit("stale", providerKeywords(stale)),
  hit("tier c", providerKeywords(stale)),
  hit("probe auth", providerKeywords(stale)),
  hit("key required", providerKeywords(stale)),
  hit("keyless", providerKeywords(stale)),
  hit("tier a", providerKeywords(keyless)),
  hit("live probed", providerKeywords(keyless)),
  hit("keyless", providerKeywords(keyless)),
  hit("key required", providerKeywords(keyless)),
  hit("tier b", providerKeywords(bare)),
  hit("keyless", providerKeywords(bare)),
  hit("key required", providerKeywords(bare)),
  providerKeywords(null),
];
console.log(JSON.stringify(out));
""")
        self.assertEqual(
            json.loads(_node(script)),
            [True, True, True, True, False,
             True, True, True, False,
             False, False, False, ""])

    def test_provider_card_badges_stated_only(self):
        card = _extract("providerCard")
        self.assertNotIn('provider.trust_tier || "B"', card)
        self.assertIn('provider.trust_tier === "A"', card)
        self.assertIn("provider.requires_key === true", card)
        self.assertIn("provider.requires_key === false", card)


def _catalog(**provider_fields):
    provider = {
        "provider_id": "p", "name": "P",
        "base_url": "https://example.com/v1",
        "access_section": "truly_free",
        "verification_status": "catalog_listed",
        "last_discovery_at": 1,
        "last_probe_at": None, "last_probe_outcome": None,
        "last_probe_ok_at": None,
        "models": [],
    }
    provider.update(provider_fields)
    return {
        "provider_models": [], "keyless_endpoints": [],
        "providers": [], "daily_free_chain": [], "infra_catalog": [],
        "providers_catalog": [provider],
    }


class AuditTrustAndKey(unittest.TestCase):
    def test_stated_values_pass(self):
        for tier in ("A", "B", "C"):
            problems = publishers.audit_catalog(
                _catalog(trust_tier=tier, requires_key=True))
            self.assertFalse(
                any("trust_tier" in p or "requires_key" in p
                    for p in problems), (tier, problems))

    def test_present_but_bad_rejected(self):
        for fields in ({"trust_tier": "D"}, {"trust_tier": None},
                       {"trust_tier": ""}, {"requires_key": "yes"},
                       {"requires_key": None}, {"requires_key": 1}):
            problems = publishers.audit_catalog(_catalog(**fields))
            self.assertTrue(
                any("bad trust_tier" in p or "bad requires_key" in p
                    for p in problems), (fields, problems))

    def test_absent_is_the_strip_shape(self):
        problems = publishers.audit_catalog(_catalog())
        self.assertFalse(
            any("trust_tier" in p or "requires_key" in p
                for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
