"""Portal badge honesty (22 Dec 2026).

Live audit: every catalog_listed provider card showed the hardcoded
badge "CATALOG LISTED · CARD/DEPOSIT" although only 3 of the 11 shown
catalog_listed providers are card_or_deposit (5 truly_free, 3
credits_only) -- the badge contradicted the access-section badge on
the same card. A live_probed provider whose last probe outcome was
auth (tokenrouter, last verified 9.9d earlier) still showed
"LIVE VERIFIED". factBadges also never rendered rph (10 live models)
or grant_tokens_total (4), and a routable deal with unstated
supports_tools rendered "TOOLS: NO".

The portal is zero-dependency vanilla JS with no JS test runner, so
these guards read docs/app.js source the way test_readme_contract
reads the README, plus cross-check the live catalog shape.
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())


class PortalBadgeHonesty(unittest.TestCase):
    def test_catalog_listed_badge_makes_no_card_claim(self):
        self.assertNotIn("CATALOG LISTED · CARD/DEPOSIT", APP_JS)
        self.assertIn('"CATALOG LISTED"', APP_JS)

    def test_live_verified_requires_ok_probe_outcome(self):
        # The LIVE VERIFIED branch must be gated on last_probe_outcome,
        # and a non-ok outcome must surface as its own badge.
        self.assertIn("provider.last_probe_outcome", APP_JS)
        self.assertIn('"PROBE: "', APP_JS)
        live_branch = APP_JS.split('"LIVE VERIFIED"')[0].rsplit("if (", 1)[-1]
        self.assertIn("last_probe_outcome", live_branch)

    def test_unknown_access_section_not_labelled_truly_free(self):
        self.assertNotIn('SECTION_LABELS[provider.access_section] || "TRULY FREE"', APP_JS)

    def test_every_numeric_limit_field_is_rendered(self):
        rendered = set(re.findall(r'\["(\w+)", "[A-Z/]+"\]', APP_JS))
        if "grant_tokens_total" in APP_JS:
            rendered.add("grant_tokens_total")
        numeric_keys = set()
        for provider in CATALOG["providers_catalog"]:
            for model in provider["models"]:
                for key, value in (model.get("limits") or {}).items():
                    if isinstance(value, (int, float)):
                        numeric_keys.add(key)
        self.assertTrue(numeric_keys, "live catalog has numeric limits")
        self.assertEqual(numeric_keys - rendered, set(),
                         "numeric limit fields the portal never renders")

    def test_unstated_tools_not_rendered_as_no(self):
        # Rendering moved to factBadges (2026-12-28 capability-false
        # wave): NO TOOLS only on a stated false, never on unstated.
        self.assertIn('deal.supports_tools === false', APP_JS)
        self.assertNotIn("TOOLS: ", APP_JS)


if __name__ == "__main__":
    unittest.main()
