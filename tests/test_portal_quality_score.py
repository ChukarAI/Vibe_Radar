"""Portal quality_score visibility (live audit 2026-12-27).

quality_score is stated on 95 of 189 live catalog models
(0.322-0.637, 44 distinct values at 3 decimals; 85 LMArena +
10 Epoch-calibrated) and buildDeals already joins it onto deal
cards, yet only the coarse QUALITY tier rendered -- two strong
models at 0.637 and 0.572 badged identically while coding/webdev
show their raw numbers, and "quality" search matched nothing.
The stated score now rides on the tier badge (source + Elo-anchor
semantics in the title, Epoch calibration named), search finds
"quality" only where a tier+score pair is stated, README documents
the score semantics, and audit_catalog rejects an out-of-range
score, a bad tier, or a tier with no score behind it.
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


class PortalQualityScore(unittest.TestCase):
    def test_live_catalog_score_spread(self):
        models = [m for p in CATALOG["providers_catalog"]
                  for m in p["models"] if m["quality_score"] is not None]
        self.assertTrue(models)
        # The gap is real: one tier band spans a wide score range,
        # so the tier alone cannot order models inside it.
        strong = [m["quality_score"] for m in models
                  if m["tier"] == "strong"]
        self.assertTrue(strong)
        self.assertGreater(max(strong) - min(strong), 0.05)
        for m in models:
            self.assertTrue(0 < m["quality_score"] < 1)
            self.assertIn(m["tier"], ("strong", "standard", "weak"))
            self.assertTrue(m["quality_source"])

    def test_badge_carries_stated_score_only(self):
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
  tier: "strong", quality_score: 0.6369,
  quality_source: "lmarena:text_style_control/overall@2026-12-24"})));
console.log(JSON.stringify(show({
  tier: "standard", quality_score: 0.5,
  quality_source: "epoch:eci@2026-12-18"})));
console.log(JSON.stringify(show({tier: "weak"})));
console.log(JSON.stringify(show({
  tier: "strong", quality_score: 1.4,
  quality_source: "lmarena:x@2026-12-24"})));
console.log(JSON.stringify(show({
  tier: "strong", quality_score: "0.6",
  quality_source: "lmarena:x@2026-12-24"})));
console.log(JSON.stringify(show({quality_score: 0.6})));
"""
        out = _node(script).splitlines()
        self.assertEqual(json.loads(out[0]), [[
            "QUALITY STRONG · 0.637",
            "lmarena:text_style_control/overall@2026-12-24 — "
            "quality_score 0.6369 (Elo expected score vs a 1400 "
            "anchor; compare overall-to-overall only)"]])
        self.assertEqual(json.loads(out[1]), [[
            "QUALITY STANDARD · 0.500",
            "epoch:eci@2026-12-18 — quality_score 0.5000 (Elo "
            "expected score vs a 1400 anchor, calibrated from "
            "Epoch ECI; compare overall-to-overall only)"]])
        # Absent / out-of-range / non-numeric scores never invent
        # a number; a score with no tier renders nothing.
        self.assertEqual(json.loads(out[2]),
                         [["QUALITY WEAK", None]])
        for line in out[3:5]:
            text, title = json.loads(line)[0]
            self.assertEqual(text, "QUALITY STRONG")
            self.assertEqual(title, "lmarena:x@2026-12-24")
        self.assertEqual(json.loads(out[5]), [])

    def test_search_quality_keyword_only_when_stated(self):
        helpers = "".join(_extract(n) for n in
                          ("limitSource", "limitBasis", "modelKeywords"))
        script = helpers + """
console.log(JSON.stringify([
  modelKeywords({id: "a", tier: "strong", quality_score: 0.6}),
  modelKeywords({id: "b", tier: "strong"}),
  modelKeywords({id: "c", quality_score: 0.6}),
  modelKeywords({id: "d"})]));
"""
        out = json.loads(_node(script))
        self.assertIn("quality", out[0])
        for hay in out[1:]:
            self.assertNotIn("quality", hay)

    def test_audit_rejects_bad_score_and_unpaired_tier(self):
        self.assertEqual(publishers.audit_catalog(
            copy.deepcopy(CATALOG)), [])
        for mutate, needle in (
                (lambda m: m.update(quality_score=1.4),
                 "bad quality_score"),
                (lambda m: m.update(quality_score=True),
                 "bad quality_score"),
                (lambda m: m.update(tier="excellent"),
                 "bad tier"),
                (lambda m: m.update(quality_score=None),
                 "tier without quality_score"),
                (lambda m: m.update(coding_rating=-3),
                 "bad coding_rating")):
            mutated = copy.deepcopy(CATALOG)
            model = next(m for p in mutated["providers_catalog"]
                         for m in p["models"] if m["quality_score"])
            mutate(model)
            problems = publishers.audit_catalog(mutated)
            self.assertTrue(any(needle in p for p in problems),
                            (needle, problems))

    def test_readme_documents_score_semantics(self):
        self.assertIn("Elo expected score", README)
        self.assertIn("1400", README)


if __name__ == "__main__":
    unittest.main()
