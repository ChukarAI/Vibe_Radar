"""Portal also_on access/probe qualifiers (2026-12-29).

Live audit: the "Same model also on" line named bare providers, so
gated routes read as equal free fallbacks. 72 of 186 catalog models
carry the line; 52 name a non-truly_free route, 18 name only gated
catalog_listed routes, and AiHubMix (card_or_deposit, catalog_listed,
never live-probed) headed all 8 OpenRouter deal cards ahead of proven
free routes. Names now carry their stated qualifier unless truly_free
and live_probed, and proven free routes sort first.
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


class PortalAlsoOnQualifiers(unittest.TestCase):
    def test_qualifiers_and_proven_free_first(self):
        script = (_extract("canonicalProviders")
                  + _extract("alsoOnNames") + """
var catalog = {providers_catalog: [
  {provider_id: "openrouter", name: "OpenRouter",
   access_section: "truly_free", verification_status: "live_probed",
   models: [{id: "a/x:free", canonical_id: "x"}]},
  {provider_id: "gated", name: "GatedHub",
   access_section: "card_or_deposit",
   verification_status: "catalog_listed",
   models: [{id: "x", canonical_id: "x"}]},
  {provider_id: "credits", name: "CreditsHub",
   access_section: "credits_only", verification_status: "live_probed",
   models: [{id: "x", canonical_id: "x"}]},
  {provider_id: "listed", name: "ListedFree",
   access_section: "truly_free", verification_status: "catalog_listed",
   models: [{id: "x", canonical_id: "x"}]},
  {provider_id: "proven", name: "ProvenFree",
   access_section: "truly_free", verification_status: "live_probed",
   models: [{id: "x", canonical_id: "x"}]},
  {provider_id: "old", name: "OldHub",
   access_section: "truly_free", verification_status: "stale",
   models: [{id: "x", canonical_id: "x"}]}
]};
var map = canonicalProviders(catalog);
console.log(JSON.stringify(alsoOnNames(map, "x", "openrouter")));
""")
        names = json.loads(_node(script).strip())
        self.assertEqual(names, [
            "ProvenFree",
            "ListedFree (catalog-listed, not live-probed)",
            "OldHub (stale)",
            "CreditsHub (credits/quota)",
            "GatedHub (card/deposit, catalog-listed, not live-probed)",
        ])

    def test_live_catalog_every_gated_route_is_qualified(self):
        # Run the real functions over the live catalog: no gated or
        # unprobed provider may appear as a bare also_on name, and a
        # proven free route never sorts behind a gated one.
        script = (_extract("canonicalProviders")
                  + _extract("alsoOnNames") + """
var catalog = JSON.parse(require("fs").readFileSync(
  "docs/catalog.json", "utf8"));
var map = canonicalProviders(catalog);
var out = [];
catalog.providers_catalog.forEach(function (p) {
  p.models.forEach(function (m) {
    out.push(alsoOnNames(map, m.canonical_id, p.provider_id));
  });
});
console.log(JSON.stringify(out));
""")
        proc = subprocess.run(
            [shutil.which("node") or "node", "-e", script],
            capture_output=True, text=True, check=True, cwd=ROOT)
        rows = json.loads(proc.stdout.strip())
        providers = {p["provider_id"]: p
                     for p in CATALOG["providers_catalog"]}
        by_name = {}
        for p in CATALOG["providers_catalog"]:
            by_name.setdefault(p["name"], p)
        qualified = bare = 0
        for names in rows:
            ranks = []
            for entry in names:
                # Provider names may contain parentheses themselves;
                # match the longest stated name that prefixes the entry.
                name = max((n for n in by_name
                            if entry == n or entry.startswith(n + " (")),
                           key=len)
                provider = by_name[name]
                proven = (provider["access_section"] == "truly_free"
                          and provider["verification_status"]
                          == "live_probed")
                if proven:
                    self.assertEqual(entry, name)
                    bare += 1
                    ranks.append(0)
                else:
                    self.assertIn(" (", entry, entry)
                    qualified += 1
                    ranks.append(1)
            self.assertEqual(ranks, sorted(ranks), names)
        self.assertTrue(qualified)
        self.assertTrue(bare)
        # The audit case itself: AiHubMix is gated + catalog_listed.
        aihubmix = providers["aihubmix"]
        self.assertEqual(aihubmix["access_section"], "card_or_deposit")
        self.assertEqual(aihubmix["verification_status"],
                         "catalog_listed")


if __name__ == "__main__":
    unittest.main()
