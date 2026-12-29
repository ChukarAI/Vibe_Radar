"""Portal context badge exactness (29 Dec 2026).

Live audit (34 providers / 186 models): fmtCtx rendered
Math.round(n / 1000) + "K CTX", so the stated context was
mislabelled on 107 of the 141 models that state one --
1,048,576 showed as "1049K CTX" (40 models), 262,144 as "262K"
(26), 1,000,000 as "1000K" (15), 131,072 as "131K" (10),
65,536 as "66K" (5). Context size is an exact stated claim,
like the grant badge before it: compact only on an exact
division (decimal first, binary next -- providers name both
256,000 and 262,144 "256K"), otherwise the full number, with
the exact token count in the badge title. The rendered label
is searchable text, like every other badge.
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


def live_contexts():
    values = set()
    for provider in CATALOG["providers_catalog"]:
        for model in provider["models"]:
            ctx = model.get("context_length")
            if isinstance(ctx, (int, float)) and ctx > 0:
                values.add(ctx)
    for model in CATALOG["provider_models"]:
        ctx = model.get("context_length")
        if isinstance(ctx, (int, float)) and ctx > 0:
            values.add(ctx)
    for endpoint in CATALOG["keyless_endpoints"]:
        for model in endpoint["models"]:
            if isinstance(model, dict):
                ctx = model.get("context_length")
                if isinstance(ctx, (int, float)) and ctx > 0:
                    values.add(ctx)
    return values


def _extract(name):
    match = re.search(r"  function %s\(.*?^  \}\n" % name,
                      APP_JS, re.S | re.M)
    assert match, name
    return match.group(0)


class PortalCtxBadge(unittest.TestCase):
    def test_no_rounded_context_badge(self):
        self.assertNotIn("Math.round(n / 1000)", APP_JS)
        self.assertIn("ctxBadge.title = ctxTitle(model.context_length)",
                      APP_JS)
        self.assertIn("ctxSpan.title = ctxTitle(deal.context_length)",
                      APP_JS)

    def test_formatter_is_exact(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available to run the portal JS")
        cases = {
            1048576: "1M CTX",      # was "1049K CTX" (40 live models)
            262144: "256K CTX",     # was "262K CTX" (26)
            1000000: "1M CTX",      # was "1000K CTX" (15)
            131072: "128K CTX",     # was "131K CTX" (10)
            65536: "64K CTX",       # was "66K CTX" (5)
            204800: "200K CTX",     # was "205K CTX" (5)
            256000: "256K CTX",     # decimal stated, stays decimal
            128000: "128K CTX",
            1024000: "1024K CTX",
            262140: "262,140 CTX",  # no exact compact form: full number
            4096: "4K CTX",
            15000: "15K CTX",
            999: "999 CTX",
        }
        values = sorted(set(cases) | live_contexts())
        script = _extract("fmtCtx") + _extract("ctxTitle") + "\n" + "\n".join(
            f"console.log({v} + '|' + fmtCtx({v}) + '|' + ctxTitle({v}));"
            for v in values)
        script += """
console.log("nulls|" + fmtCtx(0) + "|" + fmtCtx(null) + "|"
  + fmtCtx(undefined) + "|" + fmtCtx("262144") + "|" + ctxTitle(0));
"""
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, check=True).stdout
        rendered = {}
        for line in out.splitlines():
            value, badge, title = line.split("|", 2)
            rendered[value] = (badge, title)
        for value, want in cases.items():
            self.assertEqual(rendered[str(value)][0], want)
        self.assertEqual(rendered["nulls"],
                         ("null", "null|null|null|null"))
        # Every live context badge is an exact division of the
        # stated size (decimal or binary) or the full number, and
        # the title carries the exact stated token count.
        for ctx in live_contexts():
            badge, title = rendered[str(ctx)]
            self.assertEqual(
                title, f"{ctx:,} tokens context (stated)")
            number = badge[:-4]  # strip " CTX"
            if number.endswith("M"):
                parsed = {float(number[:-1]) * 1_000_000,
                          float(number[:-1]) * 1_048_576}
            elif number.endswith("K"):
                parsed = {float(number[:-1]) * 1_000,
                          float(number[:-1]) * 1_024}
            else:
                parsed = {float(number.replace(",", ""))}
            self.assertIn(ctx, parsed,
                          f"badge {badge!r} != stated context {ctx}")

    def test_ctx_label_is_searchable(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available to run the portal JS")
        script = (
            "var state = {query: ''};\n"
            + _extract("fmtCtx")
            + _extract("normSearch")
            + _extract("queryMatches")
            + _extract("limitSource")
            + _extract("limitBasis")
            + _extract("modelKeywords")
            + """
var big = {id: "x/big", context_length: 262144, billing: {},
  limits: {}};
var small = {id: "x/small", context_length: 131072, billing: {},
  limits: {}};
var unstated = {id: "x/none", context_length: 0, billing: {},
  limits: {}};
function hits(query, model) {
  state.query = query;
  return queryMatches(modelKeywords(model));
}
console.log("256k big " + hits("256k", big));
console.log("256k small " + hits("256k", small));
console.log("128k small " + hits("128k", small));
console.log("ctx unstated " + hits("ctx", unstated));
console.log("262k big " + hits("262k", big));
""")
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, check=True).stdout
        self.assertIn("256k big true", out)
        self.assertIn("256k small false", out)
        self.assertIn("128k small true", out)
        self.assertIn("ctx unstated false", out)
        self.assertIn("262k big false", out)


if __name__ == "__main__":
    unittest.main()
