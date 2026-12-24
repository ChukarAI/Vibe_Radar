"""Delisting age stamp (2026-12-24 live audit).

typhoon typhoon-v2.1-12b-instruct (catalog_listed, never probed)
and SEA-LION Llama-SEA-LION-v3.5-70B-R (auth on every probe)
published truly_free with upstream_listed=False and no age on the
delisting, while discovery succeeding every sweep kept
last_discovery_at fresh so no expiry could fire, and the portal
rendered both exactly like listed models. Z.ai flash ids are the
counter-case (unlisted yet probe-verified alive), so delisting
never deletes; upstream_delisted_since only makes its age visible.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, multi, publishers  # noqa: E402

NOW = 1_798_000_000


def _entry(models):
    return {"provider_id": "typhoon", "models": models}


class TestStampDelistedSince(unittest.TestCase):
    def test_first_delisted_observation_stamps_now(self):
        entry = _entry([{"id": "m-a", "upstream_listed": True,
                         "upstream_delisted_since": None}])
        multi._stamp_delisted_since(
            entry, [{"id": "m-a", "upstream_listed": False}], NOW)
        self.assertIs(entry["models"][0]["upstream_listed"], False)
        self.assertEqual(
            entry["models"][0]["upstream_delisted_since"], NOW)

    def test_stamp_never_restarts_while_still_delisted(self):
        entry = _entry([{"id": "m-a", "upstream_listed": False,
                         "upstream_delisted_since": NOW - 5 * 86400}])
        multi._stamp_delisted_since(
            entry, [{"id": "m-a", "upstream_listed": False}], NOW)
        self.assertEqual(entry["models"][0]["upstream_delisted_since"],
                         NOW - 5 * 86400)

    def test_relisted_clears_and_unknown_keeps_verdict(self):
        entry = _entry([{"id": "m-a", "upstream_listed": False,
                         "upstream_delisted_since": NOW - 86400}])
        # Fetch failed / no verdict: last verdict and stamp stay.
        multi._stamp_delisted_since(entry, [], NOW)
        self.assertIs(entry["models"][0]["upstream_listed"], False)
        self.assertEqual(entry["models"][0]["upstream_delisted_since"],
                         NOW - 86400)
        multi._stamp_delisted_since(
            entry, [{"id": "m-a", "upstream_listed": True}], NOW)
        self.assertIs(entry["models"][0]["upstream_listed"], True)
        self.assertIsNone(entry["models"][0]["upstream_delisted_since"])

    def test_pre_stamp_entry_initializes_to_now(self):
        entry = _entry([{"id": "m-a", "upstream_listed": False}])
        multi._stamp_delisted_since(entry, [], NOW)
        self.assertEqual(
            entry["models"][0]["upstream_delisted_since"], NOW)

    def test_carry_preserves_stamp_across_rebuild(self):
        old = {"id": "m-a", "upstream_listed": False,
               "upstream_delisted_since": NOW - 3 * 86400}
        fresh = {"id": "m-a", "context_length": 5,
                 "upstream_listed": False,
                 "upstream_delisted_since": None}
        multi._carry_stated(fresh, old)
        self.assertEqual(fresh["upstream_delisted_since"],
                         NOW - 3 * 86400)
        relisted = {"id": "m-a", "context_length": 5,
                    "upstream_listed": True,
                    "upstream_delisted_since": None}
        multi._carry_stated(relisted, old)
        self.assertIsNone(relisted["upstream_delisted_since"])


class TestPublishAndAudit(unittest.TestCase):
    def _write(self, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(catalog, {})
            return json.loads((docs / "catalog.json").read_text())

    def _catalog(self, model):
        return {"provider_models": [], "keyless_endpoints": [],
                "providers_catalog": [{
                    "provider_id": "typhoon", "name": "Typhoon",
                    "base_url": "https://api.opentyphoon.ai/v1",
                    "access_section": "truly_free",
                    "verification_status": "catalog_listed",
                    "models": [model]}]}

    def test_write_repairs_pre_stamp_delisted_and_audits_clean(self):
        out = self._write(self._catalog(
            {"id": "typhoon-v2.1-12b-instruct", "context_length": 57344,
             "upstream_listed": False, "added_at": NOW - 6 * 86400}))
        model = out["providers_catalog"][0]["models"][0]
        self.assertIs(model["upstream_listed"], False)
        self.assertIsInstance(model["upstream_delisted_since"], int)
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_write_keeps_existing_stamp_and_clears_when_listed(self):
        out = self._write(self._catalog(
            {"id": "m-a", "context_length": 1, "upstream_listed": False,
             "upstream_delisted_since": NOW - 5 * 86400,
             "added_at": NOW - 6 * 86400}))
        self.assertEqual(
            out["providers_catalog"][0]["models"][0]
            ["upstream_delisted_since"], NOW - 5 * 86400)
        out = self._write(self._catalog(
            {"id": "m-a", "context_length": 1, "upstream_listed": True,
             "upstream_delisted_since": NOW - 5 * 86400,
             "added_at": NOW - 6 * 86400}))
        self.assertIsNone(
            out["providers_catalog"][0]["models"][0]
            ["upstream_delisted_since"])
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_audit_rejects_unpaired_or_absent_stamp(self):
        out = self._write(self._catalog(
            {"id": "m-a", "context_length": 1, "upstream_listed": False,
             "upstream_delisted_since": NOW, "added_at": NOW}))
        model = out["providers_catalog"][0]["models"][0]
        model["upstream_delisted_since"] = None
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("unpaired" in p for p in problems))
        del model["upstream_delisted_since"]
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("absent" in p for p in problems))

    def test_router_card_carries_stamp(self):
        card = publishers._router_provider_card(
            {"provider_id": "typhoon", "access_section": "truly_free",
             "models": [{"id": "m-a", "upstream_listed": False,
                         "upstream_delisted_since": NOW}]}, {})
        self.assertEqual(card["models"][0]["upstream_delisted_since"],
                         NOW)

    def test_portal_badges_delisted_models(self):
        app = (Path(__file__).resolve().parent.parent
               / "docs" / "app.js").read_text()
        self.assertIn("NOT LISTED UPSTREAM", app)
        self.assertIn("upstream_delisted_since", app)


if __name__ == "__main__":
    unittest.main()
