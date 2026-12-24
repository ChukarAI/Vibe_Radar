"""Portal grant badge exactness (24 Dec 2026).

Live audit: factBadges rendered grant_tokens_total as
Math.round(n / 1e6) + "M", so BytePlus's stated 500,000-token
one-time grant (17 models + the provider-level feed deal) showed
as "1M ONE-TIME GRANT TOKENS" -- double the stated grant, on the
same card whose summary correctly said 500,000. Grant sizes are
exact claims (owner rule: one-time credits labelled with their
real size); the badge must never round one up or down.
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
FEED = json.loads((ROOT / "docs" / "feed.json").read_text())


def live_grants():
    grants = set()
    for provider in CATALOG["providers_catalog"]:
        for model in provider["models"]:
            grant = (model.get("limits") or {}).get("grant_tokens_total")
            if isinstance(grant, (int, float)):
                grants.add(grant)
    for deal in FEED["deals"]:
        grant = (deal.get("limits") or {}).get("grant_tokens_total")
        if isinstance(grant, (int, float)):
            grants.add(grant)
    return grants


class PortalGrantBadge(unittest.TestCase):
    def test_no_rounded_millions_badge(self):
        self.assertNotIn("Math.round(l.grant_tokens_total", APP_JS)
        self.assertIn("fmtGrantTokens(l.grant_tokens_total)", APP_JS)

    def test_formatter_is_exact(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available to run the portal JS")
        match = re.search(
            r"function fmtGrantTokens\(n\) \{.*?\n  \}", APP_JS, re.S)
        self.assertIsNotNone(match, "fmtGrantTokens not found in app.js")
        cases = {
            500000: "500K",        # BytePlus: was rendered "1M"
            5000000: "5M",         # APMix
            100000000: "100M",     # Atria
            150000000: "150M",     # byNara promo deal
            1500000: "1.5M",
            1234567: "1.234567M",
            999: "999",
            12345: "12,345",
        }
        values = sorted(set(cases) | live_grants())
        script = match.group(0) + "\n" + "\n".join(
            f"console.log({v} + ' ' + fmtGrantTokens({v}));" for v in values)
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, check=True).stdout
        rendered = {}
        for line in out.splitlines():
            value, badge = line.split(" ", 1)
            rendered[int(value)] = badge
        for value, want in cases.items():
            self.assertEqual(rendered[value], want)
        # Every live grant badge parses back to the exact stated size.
        for grant in live_grants():
            badge = rendered[grant]
            if badge.endswith("M"):
                parsed = float(badge[:-1]) * 1_000_000
            elif badge.endswith("K"):
                parsed = float(badge[:-1]) * 1_000
            else:
                parsed = float(badge.replace(",", ""))
            self.assertEqual(parsed, grant,
                             f"badge {badge!r} != stated grant {grant}")


if __name__ == "__main__":
    unittest.main()
