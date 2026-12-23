"""Fixed-set discovery freshness (2026-12-24 live audit).

Atria published catalog_listed with last_discovery_at 46s old while
its whole API (models + docs) answered 410 Gone and the model's
upstream_listed was None. Root cause: run_adapters passed
discovery_ok = bool(discovered) or discovery_fetch_ok, and fixed-set
adapters (Atria/AIMLAPI/Typhoon/SEA-LION/Z.ai/Gemini) return their
hardcoded set whether or not /models answered — so freshness stamped
every sweep and the 7d stale expiry could never fire for them.

Fix: discovery_ok is exactly the primary catalog fetch answering 200.
Expiry also requires no fresh ok-probe evidence, so a dead catalog
endpoint cannot clear models whose chat probes still answer (Z.ai
flash ids are unlisted yet live). audit_catalog hard-rejects the
published shape (stale with models; models past 7d quiet discovery
and quiet probes).
"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi, publishers  # noqa: E402
from src.adapters.base import BaseAdapter, ProviderSpec  # noqa: E402

DAY = 86400


def _spec(**kw):
    defaults = dict(provider_id="x", name="X",
                    base_url="https://example.invalid/v1",
                    claim_url="https://example.invalid",
                    requires_key=False, probe_mode="catalog_only")
    defaults.update(kw)
    return ProviderSpec(**defaults)


class _FixedAdapter(BaseAdapter):
    """Fixed set returned regardless of the /models fetch outcome."""

    def __init__(self, fetch_ok):
        super().__init__(_spec())
        self._fetch_ok = fetch_ok

    def discover(self):
        self.discovery_fetch_ok = self._fetch_ok
        return [{"id": "fixed-1", "context_length": 0,
                 "supports_tools": None, "upstream_listed": None}]


def _run(adapter, entry_models=None, discovery_age_days=8):
    old = int(time.time()) - discovery_age_days * DAY
    catalog = {"providers_catalog": [{
        "provider_id": "x", "name": "X",
        "verification_status": "catalog_listed",
        "last_discovery_at": old,
        "last_probe_at": None, "last_probe_outcome": None,
        "last_probe_ok_at": None,
        "models": entry_models if entry_models is not None else
        [{"id": "fixed-1", "context_length": 0, "supports_tools": None,
          "added_at": old, "last_verified": None}],
    }], "provider_models": [], "keyless_endpoints": []}
    with mock.patch.object(multi, "build_adapters", return_value=[adapter]):
        multi.run_adapters({}, catalog)
    return catalog["providers_catalog"][0], old


class TestFixedSetFreshness(unittest.TestCase):
    def test_dead_upstream_fixed_set_stales_despite_nonempty_discovery(self):
        entry, old = _run(_FixedAdapter(fetch_ok=False))
        self.assertEqual(entry["last_discovery_at"], old)
        self.assertEqual(entry["models"], [])
        self.assertEqual(entry["verification_status"], "stale")

    def test_live_fetch_fixed_set_stamps_fresh_and_keeps_models(self):
        entry, old = _run(_FixedAdapter(fetch_ok=True))
        self.assertGreater(entry["last_discovery_at"], old)
        self.assertEqual([m["id"] for m in entry["models"]], ["fixed-1"])
        self.assertNotEqual(entry["verification_status"], "stale")

    def test_recent_failure_ages_but_does_not_clear_yet(self):
        entry, old = _run(_FixedAdapter(fetch_ok=False),
                          discovery_age_days=3)
        self.assertEqual(entry["last_discovery_at"], old)
        self.assertEqual(len(entry["models"]), 1)

    def test_fresh_ok_probe_keeps_models_while_discovery_ages(self):
        now = int(time.time())
        models = [{"id": "fixed-1", "context_length": 0,
                   "supports_tools": None, "added_at": now - 30 * DAY,
                   "last_verified": now - DAY}]
        entry, old = _run(_FixedAdapter(fetch_ok=False),
                          entry_models=models)
        self.assertEqual(entry["last_discovery_at"], old)
        self.assertEqual(len(entry["models"]), 1)
        self.assertNotEqual(entry["verification_status"], "stale")

    def test_old_ok_probe_does_not_block_expiry(self):
        now = int(time.time())
        models = [{"id": "fixed-1", "context_length": 0,
                   "supports_tools": None, "added_at": now - 30 * DAY,
                   "last_verified": now - 8 * DAY}]
        entry, _old = _run(_FixedAdapter(fetch_ok=False),
                           entry_models=models)
        self.assertEqual(entry["models"], [])
        self.assertEqual(entry["verification_status"], "stale")


class TestAuditStaleShape(unittest.TestCase):
    NOW = 1_800_000_000

    def _problems(self, **provider_kw):
        provider = {"provider_id": "x",
                    "verification_status": "catalog_listed",
                    "last_discovery_at": self.NOW,
                    "last_probe_at": None, "last_probe_outcome": None,
                    "last_probe_ok_at": None,
                    "models": [{"id": "m1"}]}
        provider.update(provider_kw)
        catalog = {"generated_at": self.NOW, "provider_models": [],
                   "keyless_endpoints": [], "daily_free_chain": [],
                   "providers_catalog": [provider]}
        return publishers.audit_catalog(catalog)

    def test_stale_with_models_flagged(self):
        problems = self._problems(verification_status="stale")
        self.assertTrue(any("stale provider still publishes" in p
                            for p in problems))

    def test_quiet_discovery_and_probes_flagged(self):
        # A fresh failed probe establishes the catalog's internal now;
        # discovery and ok evidence are both >7d behind it.
        problems = self._problems(
            last_discovery_at=self.NOW - 8 * DAY,
            last_probe_at=self.NOW, last_probe_outcome="auth")
        self.assertTrue(any("stale expiry missed" in p
                            for p in problems))

    def test_fresh_ok_probe_not_flagged(self):
        problems = self._problems(
            last_discovery_at=self.NOW - 8 * DAY,
            last_probe_at=self.NOW - DAY,
            last_probe_outcome="ok",
            last_probe_ok_at=self.NOW - DAY)
        self.assertFalse(any("stale expiry missed" in p
                             for p in problems))

    def test_fresh_discovery_not_flagged(self):
        problems = self._problems()
        self.assertFalse(any("stale" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
