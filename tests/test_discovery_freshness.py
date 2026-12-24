"""Discovery freshness for healthy-but-empty providers (2026-12-19).

Live audit: Novita/TokenRa last_discovery_at was 71h old and Airforce
29.8h old while their catalog fetches answered 200 every sweep with a
genuinely empty free list (Novita: no zero-priced rows; Airforce: all
18 free chat rows provider-reported major_outage). discover() returns
[] for both fetch failure and empty-free, and _apply_freshness treated
[] as failure, so a healthy empty provider aged toward a false
"stale". A primary catalog fetch answering 200 now marks discovery
succeeded; auxiliary fetches (TokenRouter public pricing) opt out so
they cannot mask a dead key on /models.

Also: B.AI promo-watch outcome summary log (not_free probes are silent
per-model, so auth vs not_free was indistinguishable), and audit
hard-checks on verification_status / last_discovery_at.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi, publishers  # noqa: E402
from src.adapters import base as adapter_base  # noqa: E402
from src.adapters.base import BaseAdapter, ProviderSpec  # noqa: E402


def _spec(**kw):
    defaults = dict(provider_id="x", name="X",
                    base_url="https://example.invalid/v1",
                    claim_url="https://example.invalid",
                    requires_key=False)
    defaults.update(kw)
    return ProviderSpec(**defaults)


class _Resp:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


class TestDiscoveryFetchFlag(unittest.TestCase):
    def _adapter(self):
        return BaseAdapter(_spec())

    def test_primary_200_marks_discovery_ok(self):
        adapter = self._adapter()
        self.assertFalse(adapter.discovery_fetch_ok)
        with mock.patch.object(adapter_base.requests, "get",
                               return_value=_Resp(200, {"data": []})):
            status, _ = adapter.get_json("https://example.invalid/models")
        self.assertEqual(status, 200)
        self.assertTrue(adapter.discovery_fetch_ok)

    def test_non_200_does_not_mark(self):
        adapter = self._adapter()
        with mock.patch.object(adapter_base.requests, "get",
                               return_value=_Resp(401)):
            adapter.get_json("https://example.invalid/models")
        self.assertFalse(adapter.discovery_fetch_ok)

    def test_auxiliary_fetch_opts_out(self):
        # TokenRouter pricing page answering must not reset the stale
        # clock while /models 401s on a dead key.
        adapter = self._adapter()
        with mock.patch.object(adapter_base.requests, "get",
                               return_value=_Resp(200)):
            adapter.get_json("https://example.invalid/pricing",
                             counts_for_discovery=False)
        self.assertFalse(adapter.discovery_fetch_ok)

    def test_network_failure_does_not_mark(self):
        adapter = self._adapter()
        with mock.patch.object(
                adapter_base.requests, "get",
                side_effect=adapter_base.requests.RequestException("x")):
            status, payload = adapter.get_json(
                "https://example.invalid/models")
        self.assertIsNone(status)
        self.assertIsNone(payload)
        self.assertFalse(adapter.discovery_fetch_ok)


class _EmptyHealthyAdapter(BaseAdapter):
    """Catalog fetch answers 200, free list genuinely empty."""

    def discover(self):
        self.discovery_fetch_ok = True
        return []


class _DeadKeyAdapter(BaseAdapter):
    def discover(self):
        return []


class TestRunAdaptersFreshness(unittest.TestCase):
    NOW_AGE = 8 * 86400  # past the 7d stale threshold

    def _run(self, adapter):
        import time
        old = int(time.time()) - self.NOW_AGE
        catalog = {"providers_catalog": [{
            "provider_id": "x", "name": "X",
            "verification_status": "live_probed",
            "last_discovery_at": old,
            "models": [{"id": "m1", "context_length": 0,
                        "supports_tools": None}],
        }], "provider_models": [], "keyless_endpoints": []}
        with mock.patch.object(multi, "build_adapters",
                               return_value=[adapter]):
            multi.run_adapters({}, catalog)
        return catalog["providers_catalog"][0], old

    def test_healthy_empty_stamps_fresh_and_clears_carried_models(self):
        # Freshness stamp as before; model retention reversed
        # 2026-12-24 (Empero): a 200 catalog with zero free rows is
        # the authoritative empty list, so carried catalog-only
        # models are cleared, not kept forever under a fresh stamp.
        adapter = _EmptyHealthyAdapter(
            _spec(probe_mode="catalog_only"))
        entry, old = self._run(adapter)
        self.assertGreater(entry["last_discovery_at"], old)
        self.assertEqual(entry["models"], [])
        self.assertNotEqual(entry["verification_status"], "stale")

    def test_dead_key_still_stales(self):
        adapter = _DeadKeyAdapter(_spec(probe_mode="catalog_only"))
        entry, old = self._run(adapter)
        self.assertEqual(entry["last_discovery_at"], old)
        self.assertEqual(entry["models"], [])
        self.assertEqual(entry["verification_status"], "stale")


class _PromoAdapter(BaseAdapter):
    PROMO_SLICE = 4

    def __init__(self, outcomes):
        super().__init__(_spec(provider_id="bai", name="B.AI",
                               probe_mode="promo_watch"))
        self._outcomes = outcomes

    def probe(self, model_id):
        return {"outcome": self._outcomes.get(model_id, "not_free")}


class TestPromoWatchSummaryLog(unittest.TestCase):
    def test_outcome_counts_logged(self):
        adapter = _PromoAdapter({"a": "auth", "b": "not_free"})
        entry = {"provider_id": "bai", "models": []}
        pstate = {"last_promo_at": 0, "promo_cursor": 0}
        discovered = [{"id": m, "context_length": 0,
                       "supports_tools": None}
                      for m in ("a", "b", "c", "d", "e")]
        with self.assertLogs("src.multi", level="INFO") as logs:
            multi._run_promo_watch(adapter, entry, pstate, discovered,
                                   1_800_000_000, None,
                                   {"remaining": 0})
        joined = "\n".join(logs.output)
        self.assertIn("promo watch slice 4/5", joined)
        self.assertIn("'auth': 1", joined)
        self.assertIn("'not_free': 3", joined)
        self.assertEqual(entry["models"], [])


class TestAuditProviderFields(unittest.TestCase):
    def _catalog(self, **provider_kw):
        provider = {"provider_id": "x",
                    "verification_status": "live_probed",
                    "last_discovery_at": 1_800_000_000,
                    "last_probe_at": 1_800_000_000,
                    "last_probe_outcome": "ok",
                    "last_probe_ok_at": 1_800_000_000,
                    "models": []}
        provider.update(provider_kw)
        return {"provider_models": [], "keyless_endpoints": [],
                "daily_free_chain": [], "providers_catalog": [provider]}

    def test_clean_provider_passes(self):
        self.assertEqual(publishers.audit_catalog(self._catalog()), [])

    def test_bad_verification_status_flagged(self):
        problems = publishers.audit_catalog(
            self._catalog(verification_status="verified-ish"))
        self.assertTrue(any("verification_status" in p
                            for p in problems))

    def test_bad_last_discovery_at_flagged(self):
        for bad in ("yesterday", -5, True):
            problems = publishers.audit_catalog(
                self._catalog(last_discovery_at=bad))
            self.assertTrue(any("last_discovery_at" in p
                                for p in problems), bad)

    def test_missing_last_discovery_at_allowed(self):
        # Pre-field catalogs round-trip None until the next sweep
        # stamps; that is a migration state, not corruption.
        self.assertEqual(
            publishers.audit_catalog(
                self._catalog(last_discovery_at=None)), [])


if __name__ == "__main__":
    unittest.main()
