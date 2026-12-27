"""Portal wire-format visibility (live audit 2026-12-27).

wire_format was stated on 34/34 live providers (33 openai_compat, 1
cloudflare_workers_ai carrying 22 models) yet rendered, searched,
and documented nowhere: the account-templated Workers AI route sat
beside plain OpenAI-compatible base_urls with a COPY button and no
sign its wire differs, and a catalog consumer had no contract
telling it not to assume every base_url speaks the same wire. The
portal now badges the stated wire on provider cards and on keyless
cards (the endpoint's own provider's wire, never borrowed), search
carries it, the README contract documents it, and audit_catalog
rejects a present-but-blank wire (absent stays the deliberate
PUBLIC_STRIP_ROUTER_FEED shape).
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


class PortalWireFormat(unittest.TestCase):
    def test_live_catalog_states_wire_on_every_provider(self):
        providers = CATALOG["providers_catalog"]
        self.assertTrue(providers)
        self.assertTrue(all(
            isinstance(p.get("wire_format"), str) and p["wire_format"]
            for p in providers))
        # The badge is not decorative: a non-OpenAI wire exists live.
        self.assertTrue(any(p["wire_format"] != "openai_compat"
                            for p in providers))

    def test_wire_label_and_search_keywords(self):
        script = (
            "var state = {query: '', providers: ["
            "{provider_id: 'cloudflare',"
            " wire_format: 'cloudflare_workers_ai'},"
            "{provider_id: 'groq', wire_format: 'openai_compat'}]};\n"
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("wireLabel")
            + _extract("providerKeywords")
            + _extract("ownProvider")
            + """
var cf = {name: "Cloudflare Workers AI", provider_id: "cloudflare",
  access_section: "truly_free", requires_key: true,
  wire_format: "cloudflare_workers_ai"};
var groq = {name: "Groq", provider_id: "groq",
  access_section: "truly_free", requires_key: true,
  wire_format: "openai_compat"};
function hit(q, hay) { state.query = q; return queryMatches(hay); }
var out = [
  wireLabel("openai_compat"),
  wireLabel("cloudflare_workers_ai"),
  wireLabel(null), wireLabel(""), wireLabel(7),
  hit("openai", providerKeywords(groq)),
  hit("openai", providerKeywords(cf)),
  hit("workers ai", providerKeywords(cf)),
  hit("cloudflare_workers_ai", providerKeywords(cf)),
  ownProvider("groq").wire_format,
  ownProvider("missing"),
];
console.log(JSON.stringify(out));
""")
        self.assertEqual(
            json.loads(_node(script)),
            ["OPENAI-COMPATIBLE", "CLOUDFLARE WORKERS AI",
             None, None, None,
             True, False, True, True,
             "openai_compat", None])

    def test_provider_and_keyless_cards_badge_the_wire(self):
        # Both card builders consult the stated wire; keyless resolves
        # its own provider instead of borrowing another route's wire.
        self.assertIn("wireBadge(provider)", _extract("providerCard"))
        self.assertIn("wireBadge(ownProvider(endpoint.provider_id))",
                      _extract("keylessCard"))
        self.assertIn("providerKeywords(provider)",
                      _extract("renderProviders"))
        self.assertIn("providerKeywords(ownProvider(ep.provider_id))",
                      _extract("renderStatic"))


def _catalog(wire_marker):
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
    if wire_marker != "absent":
        provider["wire_format"] = wire_marker
    return {
        "provider_models": [], "keyless_endpoints": [],
        "providers": [], "daily_free_chain": [], "infra_catalog": [],
        "providers_catalog": [provider],
    }


class AuditWireFormat(unittest.TestCase):
    def test_stated_wire_passes(self):
        for wire in ("openai_compat", "cloudflare_workers_ai"):
            problems = publishers.audit_catalog(_catalog(wire))
            self.assertFalse(any("wire_format" in p for p in problems),
                             (wire, problems))

    def test_present_but_blank_wire_rejected(self):
        for wire in (None, "", 7):
            problems = publishers.audit_catalog(_catalog(wire))
            self.assertTrue(any("bad wire_format" in p
                                for p in problems), (wire, problems))

    def test_absent_wire_is_the_strip_shape(self):
        problems = publishers.audit_catalog(_catalog("absent"))
        self.assertFalse(any("wire_format" in p for p in problems),
                         problems)


if __name__ == "__main__":
    unittest.main()
