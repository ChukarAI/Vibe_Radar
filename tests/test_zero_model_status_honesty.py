"""Zero-model verification_status honesty (2026-12-24).

Live audit: 6 of 34 providers published verification_status=
live_probed with zero ok probe evidence behind the claim, all with
zero models -- cerebras (auth), novita (never probed, healthy-but-
empty), bai (not_free), dahl (auth), orcarouter (account_gated), and
tokenrouter, whose discovery stamp was 8.1d old and last ok probe
12.3d old: stale by the README definition, yet live_probed, because
_apply_freshness early-returned on zero models so stale could never
re-apply after the models were cleared and the runner re-stamped
live_probed. The portal badge hid part of it (PROBE: AUTH), but any
consumer reading verification_status alone got "models answered".

live_probed now requires ok evidence (provider stamp or per-model)
at every layer: runners downgrade centrally, publish repairs
persisted claims, audit hard-rejects both shapes plus stale-with-
fresh-evidence. The portal badges stale as STALE and a failure
outcome as itself whatever the status.
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi, publishers  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "docs" / "app.js").read_text()
CATALOG = json.loads((ROOT / "docs" / "catalog.json").read_text())
NOW = 1798200000
DAY = 86400


def _provider(pid="x", status="live_probed", outcome=None, ok_at=None,
              discovery=NOW, models=None):
    return {"provider_id": pid, "name": pid, "base_url": "https://x/v1",
            "verification_status": status,
            "last_discovery_at": discovery,
            "last_probe_at": NOW if outcome else None,
            "last_probe_outcome": outcome,
            "last_probe_ok_at": ok_at,
            "models": models or []}


def _catalog(providers):
    return {"provider_models": [], "daily_free_chain": [],
            "providers": [], "providers_catalog": providers,
            "infra_catalog": [], "keyless_endpoints": []}


class TestFreshnessZeroModelStale(unittest.TestCase):
    def test_zero_model_stale_sticks(self):
        entry = _provider(discovery=NOW - 8 * DAY, ok_at=NOW - 12 * DAY,
                          outcome="auth")
        multi._apply_freshness(entry, False, NOW)
        self.assertEqual(entry["verification_status"], "stale")
        self.assertEqual(entry["models"], [])

    def test_zero_model_fresh_ok_keeps_status(self):
        entry = _provider(discovery=NOW - 8 * DAY, ok_at=NOW - DAY,
                          outcome="ok")
        multi._apply_freshness(entry, False, NOW)
        self.assertEqual(entry["verification_status"], "live_probed")

    def test_fresh_discovery_never_stales(self):
        entry = _provider(discovery=NOW - 8 * DAY)
        multi._apply_freshness(entry, True, NOW)
        self.assertEqual(entry["last_discovery_at"], NOW)
        self.assertNotEqual(entry["verification_status"], "stale")


class TestDowngradeUnprovenLive(unittest.TestCase):
    def test_unproven_shapes_downgrade(self):
        for outcome in ("auth", "account_gated", "not_free", "dead",
                        "transient", None):
            entry = _provider(outcome=outcome)
            multi._downgrade_unproven_live(entry)
            self.assertEqual(entry["verification_status"],
                             "catalog_listed", outcome)

    def test_ok_evidence_keeps_live_probed(self):
        for entry in (
                _provider(outcome="auth", ok_at=NOW - DAY),
                _provider(models=[{"id": "m", "probe_ok": 1}]),
                _provider(models=[{"id": "m",
                                   "last_probe_outcome": "ok"}]),
                _provider(models=[{"id": "m",
                                   "last_verified": NOW - DAY}])):
            multi._downgrade_unproven_live(entry)
            self.assertEqual(entry["verification_status"], "live_probed")

    def test_stale_untouched(self):
        entry = _provider(status="stale", outcome="auth",
                          discovery=NOW - 8 * DAY)
        multi._downgrade_unproven_live(entry)
        self.assertEqual(entry["verification_status"], "stale")


class TestPublishRepair(unittest.TestCase):
    def test_status_helper_shapes(self):
        cases = [
            # (provider, expected)
            (_provider(outcome="auth"), "catalog_listed"),
            (_provider(outcome="account_gated"), "catalog_listed"),
            (_provider(), "catalog_listed"),  # novita: never probed
            (_provider(outcome="auth", discovery=NOW - 8 * DAY,
                       ok_at=NOW - 12 * DAY), "stale"),
            (_provider(outcome="auth", ok_at=NOW - DAY), "live_probed"),
            (_provider(status="stale", discovery=NOW), "catalog_listed"),
            (_provider(status="stale", discovery=NOW - 8 * DAY,
                       ok_at=NOW - DAY), "live_probed"),
            (_provider(status="catalog_listed"), "catalog_listed"),
        ]
        for provider, expected in cases:
            got = publishers._verification_status(
                provider, provider["models"],
                provider["last_probe_ok_at"], NOW)
            self.assertEqual(got, expected, provider)

    def test_live_catalog_round_trip_repairs_exactly_six(self):
        # The persisted live catalog carries the pre-fix shapes; a
        # publish round-trip must repair exactly those 6 statuses
        # (5 unproven live_probed -> catalog_listed, tokenrouter ->
        # stale) and the result must audit clean. generated_at is
        # pinned to the catalog's own so ages match the audit.
        import copy
        import tempfile
        from unittest import mock

        from src import config
        catalog = copy.deepcopy(CATALOG)
        before = {p["provider_id"]: p["verification_status"]
                  for p in catalog["providers_catalog"]}
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"), \
                    mock.patch.object(publishers.time, "time",
                                      return_value=catalog["generated_at"]):
                publishers.write_catalog(catalog, {})
            out = json.loads((docs / "catalog.json").read_text())
        changed = {p["provider_id"]: p["verification_status"]
                   for p in out["providers_catalog"]
                   if p["verification_status"]
                   != before[p["provider_id"]]}
        # Exactly these repairs while the pre-fix shapes persist;
        # once a sweep publishes the repaired catalog the same
        # round-trip changes nothing (subset, not equality, so the
        # guard survives its own fix landing).
        expected = {
            "cerebras": "catalog_listed", "novita": "catalog_listed",
            "bai": "catalog_listed", "dahl": "catalog_listed",
            "orcarouter": "catalog_listed", "tokenrouter": "stale"}
        self.assertEqual(changed,
                         {k: v for k, v in expected.items()
                          if k in changed})
        self.assertEqual(publishers.audit_catalog(out), [])


class TestAuditRejects(unittest.TestCase):
    def test_live_probed_no_ok_ever_zero_models(self):
        for outcome in ("auth", "account_gated", "not_free", None):
            problems = publishers.audit_catalog(
                _catalog([_provider(outcome=outcome)]))
            self.assertTrue(any("live_probed with no ok" in p
                                for p in problems), (outcome, problems))

    def test_stale_shaped_not_stale(self):
        problems = publishers.audit_catalog(_catalog([_provider(
            outcome="auth", discovery=NOW - 8 * DAY,
            ok_at=NOW - 12 * DAY)]))
        self.assertTrue(any("not stale" in p for p in problems),
                        problems)

    def test_stale_with_fresh_evidence(self):
        problems = publishers.audit_catalog(_catalog([_provider(
            status="stale", discovery=NOW)]))
        self.assertTrue(any("stale but" in p for p in problems),
                        problems)

    def test_honest_shapes_pass(self):
        providers = [
            _provider("a", status="catalog_listed", outcome="auth"),
            _provider("b", status="stale", outcome="auth",
                      discovery=NOW - 8 * DAY, ok_at=NOW - 12 * DAY),
            _provider("c", outcome="ok", ok_at=NOW),
            # A fresh provider keeps catalog_now honest for the rest.
            _provider("d", status="catalog_listed"),
        ]
        self.assertEqual(publishers.audit_catalog(_catalog(providers)),
                         [])


class TestPortalBadge(unittest.TestCase):
    def test_stale_badges_as_stale(self):
        self.assertIn('"STALE"', APP_JS)
        self.assertIn('provider.verification_status === "stale"', APP_JS)

    def test_failure_outcome_badges_regardless_of_status(self):
        probe_branch = APP_JS.split('"PROBE: "')[0].rsplit("else if (", 1)[-1]
        self.assertIn("last_probe_outcome", probe_branch)
        self.assertNotIn("live_probed", probe_branch)


if __name__ == "__main__":
    unittest.main()
