"""Portal P50 sample-count honesty (live audit 2026-12-27).

latency_p50_ms is measured on 63 of 188 live catalog models, but
8 of them rest on 1-2 latency samples (3 on a single probe) and 35
publish samples != probe_ok: samples is the rolling window (last
20 probe latencies), not the all-time probe counter the badge
title quoted. A one-probe p50 badged exactly like a 20-sample one.
The P50 badge now carries the stated window size, deal cards join
samples from the live catalog model in buildDeals (feed deals
carry neither p50 nor samples), search finds "samples" only where
a count is stated, README documents latency_samples /
latency_measured_at / samples semantics, and audit_catalog rejects
a samples count the published window cannot support (window size,
or window+1 for the single latency_ms fallback).
"""
import copy
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from src import publishers

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
README = (ROOT / "README.md").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())
# Legacy published catalog may still carry internal keyless maps
# (stripped at publish since 2026-12-30); audit baseline is the
# public shape.
for _ep in CATALOG.get("keyless_endpoints", []):
    _ep.pop("model_health", None)
    _ep.pop("model_metadata", None)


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


class PortalP50Samples(unittest.TestCase):
    def test_live_catalog_p50_sample_spread(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"] if m["latency_p50_ms"]]
        self.assertTrue(models)
        # The honesty gap is real in the shipped catalog: some p50
        # values rest on 1-2 samples, others on a fuller window,
        # and samples is not the probe counter.
        self.assertTrue(any(m["samples"] <= 2 for m in models))
        self.assertTrue(any(m["samples"] >= 10 for m in models))
        self.assertTrue(any(m["samples"] != m["probe_ok"]
                            for m in models))
        for m in models:
            self.assertEqual(m["samples"], len(m["latency_samples"]))

    def test_badge_carries_stated_sample_count_only(self):
        script = """
function el(tag, className, text) {
  return {tag: tag, className: className, text: text};
}
""" + _extract("qualityBadges") + """
function show(obj) {
  return qualityBadges(obj).map(function (b) {
    return [b.text, b.title || null];
  });
}
console.log(JSON.stringify(show({
  latency_p50_ms: 430, samples: 1, probe_ok: 1, probe_total: 1})));
console.log(JSON.stringify(show({
  latency_p50_ms: 919, samples: 10, probe_ok: 53, probe_total: 53})));
console.log(JSON.stringify(show({
  latency_p50_ms: 454, probe_ok: 3, probe_total: 3})));
console.log(JSON.stringify(show({
  latency_p50_ms: 454, samples: 0, probe_ok: 3, probe_total: 3})));
console.log(JSON.stringify(show({
  latency_p50_ms: 454, samples: 2.5, probe_ok: 3, probe_total: 3})));
console.log(JSON.stringify(show({samples: 10})));
"""
        out = _node(script).splitlines()
        self.assertEqual(json.loads(out[0]), [[
            "P50 430MS · 1 SAMPLE",
            "p50 over 1 latency sample; probe 1/1 ok"]])
        self.assertEqual(json.loads(out[1]), [[
            "P50 919MS · 10 SAMPLES",
            "p50 over 10 latency samples; probe 53/53 ok"]])
        # Absent / zero / non-integer counts never invent a number.
        for line in out[2:5]:
            self.assertEqual(json.loads(line),
                             [["P50 454MS", "probe 3/3 ok"]])
        self.assertEqual(json.loads(out[5]), [])

    def test_search_samples_keyword_only_when_stated(self):
        helpers = "".join(_extract(n) for n in
                          ("limitSource", "limitBasis", "modelKeywords"))
        script = helpers + """
console.log(JSON.stringify([
  modelKeywords({id: "a", latency_p50_ms: 100, samples: 3}),
  modelKeywords({id: "b", latency_p50_ms: 100}),
  modelKeywords({id: "c", samples: 3})]));
"""
        out = json.loads(_node(script))
        self.assertIn("samples", out[0])
        self.assertIn("p50", out[1])
        self.assertNotIn("samples", out[1])
        self.assertNotIn("samples", out[2])

    def test_build_deals_joins_samples(self):
        helpers = "".join(_extract(n) for n in
                          ("chainPositions", "canonicalProviders", "alsoOnNames",
                           "buildDeals"))
        script = helpers + """
var catalog = {provider_models: [
  {id: "google/gemma:free", provider: "google", model_id: "gemma",
   latency_p50_ms: 430, samples: 1, probe_ok: 1, probe_total: 1},
  {id: "nvidia/omni:free", provider: "nvidia", model_id: "omni",
   latency_p50_ms: 254, samples: 9, probe_ok: 8, probe_total: 8}]};
var feed = {deals: [
  {key: "google:gemma", status: "active", routable: true,
   openrouter_id: "google/gemma:free"},
  {key: "old:gone", status: "expired", routable: true,
   openrouter_id: "google/gemma:free"}]};
console.log(JSON.stringify(buildDeals(feed, catalog).map(
  function (d) {
    return [d.openrouter_id, d.status,
            d.samples === undefined ? null : d.samples];
  })));
"""
        # Active feed deal joins the live sample count; the expired
        # copy stays historical; the synthesized deal carries its own.
        self.assertEqual(json.loads(_node(script)), [
            ["google/gemma:free", "active", 1],
            ["google/gemma:free", "expired", None],
            ["nvidia/omni:free", "active", 9]])

    def test_audit_rejects_unsupported_sample_count(self):
        self.assertEqual(publishers.audit_catalog(
            copy.deepcopy(CATALOG)), [])
        mutated = copy.deepcopy(CATALOG)
        model = next(m for p in mutated["providers_catalog"]
                     for m in p["models"] if m["latency_p50_ms"])
        model["samples"] = len(model["latency_samples"]) + 5
        problems = publishers.audit_catalog(mutated)
        self.assertTrue(any("samples=" in p for p in problems),
                        problems)
        # The documented fallback (window empty, p50 from the
        # single latency_ms) stays legal: samples == len + 1.
        fallback = copy.deepcopy(CATALOG)
        model = next(m for p in fallback["providers_catalog"]
                     for m in p["models"] if m["latency_p50_ms"])
        model["samples"] = len(model["latency_samples"]) + 1
        problems = publishers.audit_catalog(fallback)
        self.assertFalse(any("samples=" in p for p in problems),
                         problems)

    def test_readme_documents_latency_window(self):
        for field in ("latency_samples", "latency_measured_at",
                      "samples"):
            self.assertIn(f"`{field}`", README)


if __name__ == "__main__":
    unittest.main()
