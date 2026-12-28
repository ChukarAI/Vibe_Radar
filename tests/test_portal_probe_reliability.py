"""Portal probe-reliability visibility (2026-12-25).

Live audit: success_rate is measured on 66 of 190 catalog models
(26 below 100%, 7 below 50%, 1 at 0%) and 4 models carry a failed
last probe (transient/auth), yet the portal rendered neither -- a
model answering 1 of 3 probes looked exactly like one answering
12 of 12. The PROBE % OK badge renders only with the ok/total
counters behind the rate, a failed last probe badges as itself,
deal cards join both from the live catalog model in buildDeals
(feed deals carry neither field), and unprobed models render
nothing.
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


class PortalProbeReliability(unittest.TestCase):
    def test_live_catalog_has_reliability_to_show(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"]]
        self.assertTrue(any(
            isinstance(m["success_rate"], (int, float))
            and m["success_rate"] < 0.5 for m in models))
        self.assertTrue(any(
            m["last_probe_outcome"] not in (None, "ok") for m in models))

    def test_badges_only_with_counters_behind_rate(self):
        match = re.search(r"  function reliabilityBadges\(.*?\n  \}\n",
                          APP_JS, re.S)
        self.assertTrue(match)
        script = """
function el(tag, className, text) {
  return {tag: tag, className: className, text: text};
}
""" + match.group(0) + """
function show(obj) {
  return reliabilityBadges(obj).map(function (b) {
    return [b.className, b.text, b.title || null];
  });
}
console.log(JSON.stringify(show({
  success_rate: 1.0, probe_ok: 12, probe_total: 12,
  last_probe_outcome: "ok"})));
console.log(JSON.stringify(show({
  success_rate: 0.3333, probe_ok: 1, probe_total: 3,
  last_probe_outcome: "transient"})));
console.log(JSON.stringify(show({
  success_rate: 0.75, probe_ok: 3, probe_total: 4})));
console.log(JSON.stringify(show({success_rate: 0.5})));
console.log(JSON.stringify(show({
  success_rate: null, probe_ok: 0, probe_total: 0})));
console.log(JSON.stringify(show({
  success_rate: 1.5, probe_ok: 3, probe_total: 2})));
console.log(JSON.stringify(show({})));
"""
        out = _node(script).splitlines()
        self.assertEqual(json.loads(out[0]), [
            ["badge identity-verified", "PROBE 100% OK",
             "probe 12/12 ok"]])
        self.assertEqual(json.loads(out[1]), [
            ["badge identity-suspect", "PROBE 33% OK",
             "probe 1/3 ok"],
            ["badge identity-suspect", "LAST PROBE: TRANSIENT", None]])
        self.assertEqual(json.loads(out[2]), [
            ["badge fact", "PROBE 75% OK", "probe 3/4 ok"]])
        for line in out[3:]:
            self.assertEqual(json.loads(line), [])

    def test_build_deals_joins_catalog_reliability(self):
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
   success_rate: 0.5, last_probe_outcome: "transient",
   probe_ok: 1, probe_total: 2},
  {id: "nvidia/omni:free", provider: "nvidia", model_id: "omni",
   success_rate: 1.0, last_probe_outcome: "ok",
   probe_ok: 8, probe_total: 8}]};
var feed = {deals: [
  {key: "google:gemma", status: "active", routable: true,
   openrouter_id: "google/gemma:free"},
  {key: "old:gone", status: "expired", routable: true,
   openrouter_id: "google/gemma:free"}]};
console.log(JSON.stringify(buildDeals(feed, catalog).map(
  function (d) {
    return [d.openrouter_id, d.status,
            d.success_rate === undefined ? null : d.success_rate,
            d.last_probe_outcome || null];
  })));
"""
        out = _node(script)
        # Active feed deal joins live reliability; the expired copy
        # stays historical (no join); the never-announced catalog
        # model synthesizes with its measured rate.
        self.assertEqual(json.loads(out), [
            ["google/gemma:free", "active", 0.5, "transient"],
            ["google/gemma:free", "expired", None, None],
            ["nvidia/omni:free", "active", 1.0, "ok"]])


if __name__ == "__main__":
    unittest.main()
