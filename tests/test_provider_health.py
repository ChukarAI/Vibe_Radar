"""Provider-level health stamp (2026-12-21).

Live audit: provider freshness was only readable by scanning every
model — Cloudflare stamps 1 of 22 models (canary), catalog-only
offers stamp none, and account-gated probes (OrcaRouter) publish no
model at all, so a consumer could not tell a gated-but-probed
provider from a never-probed one. Providers now carry
last_probe_at / last_probe_outcome / last_probe_ok_at, recorded at
probe time in multi.py and derived from model evidence at publish
time for entries predating the stamp.
"""
import unittest

from src import multi
from src.publishers import _provider_health_stamp, audit_catalog


class _Adapter:
    keys = ["k"]


def _probe(outcome, detail=None):
    return {"outcome": outcome, "detail": detail}


class TestStampProviderProbe(unittest.TestCase):
    def test_ok_sets_all_three(self):
        entry = {}
        multi._stamp_provider_probe(entry, _Adapter(), _probe("ok"), 100)
        self.assertEqual(entry, {"last_probe_at": 100,
                                 "last_probe_outcome": "ok",
                                 "last_probe_ok_at": 100})

    def test_failure_keeps_last_ok(self):
        entry = {"last_probe_at": 50, "last_probe_outcome": "ok",
                 "last_probe_ok_at": 50}
        multi._stamp_provider_probe(
            entry, _Adapter(), _probe("transient"), 100)
        self.assertEqual(entry["last_probe_at"], 100)
        self.assertEqual(entry["last_probe_outcome"], "transient")
        self.assertEqual(entry["last_probe_ok_at"], 50)

    def test_account_gated_outcome(self):
        entry = {}
        multi._stamp_provider_probe(
            entry, _Adapter(),
            _probe("transient",
                   "Free models are not available to this account yet"),
            100)
        self.assertEqual(entry["last_probe_outcome"], "account_gated")
        self.assertIsNone(entry["last_probe_ok_at"])

    def test_not_free_outcome(self):
        entry = {}
        multi._stamp_provider_probe(
            entry, _Adapter(), _probe("not_free"), 100)
        self.assertEqual(entry["last_probe_outcome"], "not_free")

    def test_unknown_outcome_maps_transient(self):
        entry = {}
        multi._stamp_provider_probe(
            entry, _Adapter(), _probe("weird"), 100)
        self.assertEqual(entry["last_probe_outcome"], "transient")


class TestProviderHealthStampDerivation(unittest.TestCase):
    def test_explicit_stamp_wins_over_models(self):
        provider = {
            "last_probe_at": 200, "last_probe_outcome": "account_gated",
            "last_probe_ok_at": None,
            "models": [{"id": "m", "last_probe_at": 100,
                        "last_probe_outcome": "ok",
                        "last_verified": 100}],
        }
        self.assertEqual(_provider_health_stamp(provider), {
            "last_probe_at": 200, "last_probe_outcome": "account_gated",
            "last_probe_ok_at": None})

    def test_derives_from_models(self):
        provider = {"models": [
            {"id": "a", "last_probe_at": 100,
             "last_probe_outcome": "ok", "last_verified": 100},
            {"id": "b", "last_probe_at": 150,
             "last_probe_outcome": "transient", "last_verified": 90},
            {"id": "c", "last_probe_at": None,
             "last_probe_outcome": None, "last_verified": None},
        ]}
        self.assertEqual(_provider_health_stamp(provider), {
            "last_probe_at": 150, "last_probe_outcome": "transient",
            "last_probe_ok_at": 100})

    def test_canary_last_verified_is_ok_evidence(self):
        # Canary-riding models carry last_verified from the canary
        # success but no per-model stamp of their own.
        provider = {"models": [
            {"id": "canary", "last_probe_at": 300,
             "last_probe_outcome": "ok", "last_verified": 300},
            {"id": "rider", "last_probe_at": None,
             "last_probe_outcome": None, "last_verified": 300},
        ]}
        stamp = _provider_health_stamp(provider)
        self.assertEqual(stamp["last_probe_at"], 300)
        self.assertEqual(stamp["last_probe_ok_at"], 300)

    def test_never_probed_is_honest_nulls(self):
        provider = {"models": [
            {"id": "offer", "last_probe_at": None,
             "last_probe_outcome": None, "last_verified": None}]}
        self.assertEqual(_provider_health_stamp(provider), {
            "last_probe_at": None, "last_probe_outcome": None,
            "last_probe_ok_at": None})

    def test_invalid_explicit_falls_back_to_derivation(self):
        provider = {
            "last_probe_at": 100, "last_probe_outcome": "bogus",
            "last_probe_ok_at": 500,
            "models": [{"id": "m", "last_probe_at": 80,
                        "last_probe_outcome": "ok",
                        "last_verified": 80}],
        }
        self.assertEqual(_provider_health_stamp(provider), {
            "last_probe_at": 80, "last_probe_outcome": "ok",
            "last_probe_ok_at": 80})


class TestKeylessTombstoneStamp(unittest.TestCase):
    def test_pollinations_dead_probe_stamps_provider(self):
        catalog = {"keyless_endpoints": [{
            "name": "Pollinations Text", "models": [],
            "model_health": {"openai-fast": {
                "last_probe_at": 500, "last_probe_outcome": "dead",
                "http_status": 400}},
            "last_verified": 500,
        }]}
        entries = multi._keyless_provider_entries(catalog, 600)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["last_probe_at"], 500)
        self.assertEqual(entries[0]["last_probe_outcome"], "dead")
        # Endpoint last_verified is check time, not ok evidence.
        self.assertIsNone(entries[0]["last_probe_ok_at"])


def _catalog_with_provider(provider):
    return {"provider_models": [], "keyless_endpoints": [],
            "providers_catalog": [provider], "daily_free_chain": []}


def _provider(**overrides):
    base = {"provider_id": "p", "verification_status": "live_probed",
            "last_discovery_at": 100, "last_probe_at": 100,
            "last_probe_outcome": "ok", "last_probe_ok_at": 100,
            "models": []}
    base.update(overrides)
    return base


class TestAuditProviderStamp(unittest.TestCase):
    def test_valid_stamp_passes(self):
        self.assertEqual(
            audit_catalog(_catalog_with_provider(_provider())), [])

    def test_null_stamp_passes(self):
        provider = _provider(last_probe_at=None, last_probe_outcome=None,
                             last_probe_ok_at=None,
                             verification_status="catalog_listed")
        self.assertEqual(
            audit_catalog(_catalog_with_provider(provider)), [])

    def test_missing_field_fails(self):
        provider = _provider()
        del provider["last_probe_ok_at"]
        problems = audit_catalog(_catalog_with_provider(provider))
        self.assertTrue(any("missing last_probe_ok_at" in p
                            for p in problems))

    def test_unpaired_and_future_ok_fail(self):
        provider = _provider(last_probe_outcome=None,
                             last_probe_ok_at=200)
        problems = audit_catalog(_catalog_with_provider(provider))
        self.assertTrue(any("unpaired provider health stamp" in p
                            for p in problems))
        self.assertTrue(any("after last_probe_at" in p
                            for p in problems))

    def test_bad_outcome_fails(self):
        provider = _provider(last_probe_outcome="bogus")
        problems = audit_catalog(_catalog_with_provider(provider))
        self.assertTrue(any("bad provider last_probe_outcome" in p
                            for p in problems))


if __name__ == "__main__":
    unittest.main()
