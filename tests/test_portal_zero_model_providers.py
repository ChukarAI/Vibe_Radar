"""Portal zero-model providers (23 Dec 2026).

Live audit: the portal section titled ALL PROVIDERS silently hid
every provider with no published models -- 6 of 31 live providers
(novita, airforce, bai auth, orcarouter account_gated, pollinations
dead, tokenra). The account-gated provider whose gate is the owner's
next action was not findable on the portal at all, and searching its
name returned nothing. Zero-model providers now render with the
empty reason the last probe/catalog check actually proved; a
live_probed provider with no models and no probe outcome must not
claim LIVE VERIFIED (novita's shape) or CATALOG LISTED.

Zero-dependency vanilla JS with no JS test runner, so these guards
read docs/app.js source plus cross-check the catalog shape, the way
test_portal_badges does.
"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())


class PortalZeroModelProviders(unittest.TestCase):
    def test_zero_model_providers_are_not_filtered_out(self):
        self.assertNotIn("Array.isArray(p.models) && p.models.length", APP_JS)
        self.assertIn("return p && typeof p === \"object\" && Array.isArray(p.models);",
                      APP_JS)

    def test_empty_reason_covers_each_probe_outcome(self):
        for outcome in ("account_gated", "auth", "dead", "transient",
                        "not_free"):
            self.assertIn(outcome + ":", APP_JS,
                          "no empty-reason note for probe outcome " + outcome)
        self.assertIn("No free models listed right now", APP_JS)
        self.assertIn("No free models discovered right now", APP_JS)
        # Stale zero-model providers (atria/tokenrouter shape) badge
        # STALE and explain the 7-day horizon, never CATALOG LISTED.
        self.assertIn('"STALE"', APP_JS)
        self.assertIn("no successful catalog check or probe for over 7 days",
                      APP_JS)

    def test_no_models_no_outcome_is_not_live_verified(self):
        live_branch = APP_JS.split('"LIVE VERIFIED"')[0].rsplit("if (", 1)[-1]
        self.assertIn("hasModels", live_branch)
        self.assertIn('"NO MODELS RIGHT NOW"', APP_JS)

    def test_zero_model_hidden_under_model_quick_filters(self):
        self.assertIn('if (state.quick !== "all") return;', APP_JS)

    def test_catalog_actually_has_zero_model_providers(self):
        empty = [p for p in CATALOG["providers_catalog"] if not p["models"]]
        self.assertTrue(empty, "catalog has zero-model providers to render")
        outcomes = {p.get("last_probe_outcome") for p in empty}
        # Every live empty shape must have a note/badge path above:
        # a named outcome, catalog_listed, live_probed with none, or
        # stale (atria stale-cleared 2026-12-30 with no probe outcome;
        # the portal badges STALE with its own empty note). CI ignores
        # docs/**, so a sweep commit can land a new empty shape
        # without running this guard -- it must enumerate every
        # verification_status the catalog can publish.
        for provider in empty:
            self.assertTrue(
                provider.get("last_probe_outcome")
                or provider["verification_status"] in (
                    "catalog_listed", "live_probed", "stale"),
                provider["provider_id"])
        self.assertTrue(outcomes)


if __name__ == "__main__":
    unittest.main()
