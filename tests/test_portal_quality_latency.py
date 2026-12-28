"""Portal benchmark-tier + latency visibility (2026-12-25).

Live audit: tier is stated on 97 of 190 catalog models (40 strong)
and latency_p50_ms measured on 65, yet the portal rendered neither
on any model row or deal card, while ctx/tools/vision/limits all
show -- the two signals Router ranks by were invisible to a human
reader, and there was no way to filter to strong models. Tier now
renders only when the benchmark tables cover the model (source in
the badge title), P50 only when a probe measured it (ok/total in
the title), deal cards join both from the live catalog model in
buildDeals (feed deals carry neither field), and a STRONG quick
filter covers deals and provider models alike.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
INDEX = (ROOT / "docs" / "index.html").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())


def _node(script):
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node not available to run the portal JS")
    return subprocess.run([node, "-e", script], capture_output=True,
                          text=True, check=True).stdout


class PortalQualityLatency(unittest.TestCase):
    def test_live_catalog_has_tier_and_latency_to_show(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any(m["tier"] == "strong" for m in models))
        self.assertTrue(any(m["latency_p50_ms"] for m in models))

    def test_strong_chip_and_filters_exist(self):
        self.assertIn('data-quick="strong"', INDEX)
        self.assertEqual(APP_JS.count('case "strong": return'), 2)

    def test_badges_only_when_stated_or_measured(self):
        match = re.search(r"  function qualityBadges\(.*?\n  \}\n",
                          APP_JS, re.S)
        self.assertTrue(match)
        script = """
function el(tag, className, text) {
  return {tag: tag, className: className, text: text};
}
""" + match.group(0) + """
function show(obj) {
  return qualityBadges(obj).map(function (b) {
    return [b.className, b.text, b.title || null];
  });
}
console.log(JSON.stringify(show({
  tier: "strong", quality_source: "lmarena:x@2026-12-24",
  latency_p50_ms: 454, probe_ok: 3, probe_total: 3})));
console.log(JSON.stringify(show({tier: "weak"})));
console.log(JSON.stringify(show({tier: null, latency_p50_ms: null})));
console.log(JSON.stringify(show({})));
console.log(JSON.stringify(show({
  tier: "excellent", latency_p50_ms: 0})));
"""
        out = _node(script).splitlines()
        self.assertEqual(json.loads(out[0]), [
            ["badge quality-strong", "QUALITY STRONG",
             "lmarena:x@2026-12-24"],
            ["badge fact", "P50 454MS", "probe 3/3 ok"]])
        self.assertEqual(json.loads(out[1]),
                         [["badge quality-weak", "QUALITY WEAK", None]])
        for line in out[2:]:
            self.assertEqual(json.loads(line), [])

    def test_build_deals_joins_catalog_tier_and_latency(self):
        match = re.search(r"  function buildDeals\(.*?\n  \}\n",
                          APP_JS, re.S)
        self.assertTrue(match)
        helpers = "".join(
            re.search(r"  function " + n + r"\(.*?" + r"\n  \}\n",
                      APP_JS, re.S).group(0)
            for n in ("chainPositions", "canonicalProviders", "alsoOnNames"))
        script = helpers + match.group(0) + """
var catalog = {provider_models: [
  {id: "google/gemma:free", provider: "google", model_id: "gemma",
   tier: "strong", quality_score: 0.57,
   quality_source: "lmarena:x@2026-12-24",
   latency_p50_ms: 919, probe_ok: 1, probe_total: 1},
  {id: "nvidia/omni:free", provider: "nvidia", model_id: "omni",
   tier: null, quality_score: null, quality_source: null,
   latency_p50_ms: 254, probe_ok: 8, probe_total: 8}]};
var feed = {deals: [
  {key: "google:gemma", status: "active", routable: true,
   openrouter_id: "google/gemma:free"},
  {key: "old:gone", status: "expired", routable: true,
   openrouter_id: "google/gemma:free"}]};
console.log(JSON.stringify(buildDeals(feed, catalog).map(
  function (d) {
    return [d.openrouter_id, d.status, d.tier || null,
            d.latency_p50_ms || null];
  })));
"""
        out = _node(script)
        # Active feed deal joins live tier/latency; the expired copy
        # stays historical (no join); the never-announced catalog
        # model synthesizes with its measured latency and honest
        # null tier.
        self.assertEqual(json.loads(out), [
            ["google/gemma:free", "active", "strong", 919],
            ["google/gemma:free", "expired", None, None],
            ["nvidia/omni:free", "active", None, 254]])


if __name__ == "__main__":
    unittest.main()
