"""Authoritative-empty discovery (2026-12-24, Empero audit).

Live audit: Empero's public /v1/models answered 200 with 5 rows and
zero free chat models (the free rows from 2026-12-21 are gone, the
published model is not even listed), yet the catalog kept publishing
empero/NemoChonk-Nano-95B-A7B-Preview as truly_free/catalog_listed
with last_discovery_at fresh every sweep. Every runner treated an
empty discover() as "fetch failed, keep everything", and the 200
fetch stamped discovery fresh, so neither pruning nor the 7d stale
expiry could ever fire: a carried model was immortal once its
provider's free list emptied completely.

discovery_fetch_ok (primary catalog fetch answered 200) is exactly
the signal that separates authoritative-empty from fetch-failed:
catalog-only sync clears, canary prunes, live accrues delisting
strikes (MAX_STRIKES spaced episodes, so one glitchy empty response
cannot clear a probed provider). A failed fetch still keeps
everything in all three modes.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi  # noqa: E402
from src.adapters.base import ProviderSpec  # noqa: E402

NOW = 1798088420


def _spec(mode):
    return ProviderSpec(
        provider_id="x", name="X", base_url="https://example.invalid/v1",
        claim_url="https://example.invalid", requires_key=False,
        probe_mode=mode,
    )


class _StubAdapter:
    def __init__(self, mode, fetch_ok):
        self.spec = _spec(mode)
        self.discovery_fetch_ok = fetch_ok
        self.probe_calls = []

    def probe(self, model_id):
        self.probe_calls.append(model_id)
        return {"outcome": "ok", "supports_tools": None,
                "measured_limits": {}, "quota": False,
                "latency_ms": 100, "echoed_model": model_id,
                "prompt_tokens": 2}


def _entry():
    return {"provider_id": "x", "models": [
        {"id": "m1", "context_length": 0, "supports_tools": None,
         "added_at": NOW - 86400, "last_verified": NOW - 3600},
    ]}


def _pstate():
    return {"pending": [], "strikes": {}, "dead": {}, "auth_holds": {},
            "snapshot_taken": True, "baseline_done": True,
            "last_canary_at": NOW, "canary_cursor": 0}


class CatalogOnlyEmpty(unittest.TestCase):
    def test_fetch_ok_empty_clears_carried_models(self):
        adapter = _StubAdapter("catalog_only", fetch_ok=True)
        entry = _entry()
        multi._run_catalog_only(adapter, entry, [], NOW)
        self.assertEqual(entry["models"], [])
        self.assertEqual(entry["verification_status"], "catalog_listed")

    def test_failed_fetch_keeps_carried_models(self):
        adapter = _StubAdapter("catalog_only", fetch_ok=False)
        entry = _entry()
        multi._run_catalog_only(adapter, entry, [], NOW)
        self.assertEqual([m["id"] for m in entry["models"]], ["m1"])


class CanaryEmpty(unittest.TestCase):
    def test_fetch_ok_empty_prunes_all(self):
        adapter = _StubAdapter("canary", fetch_ok=True)
        entry = _entry()
        multi._run_canary(adapter, entry, _pstate(), [], NOW)
        self.assertEqual(entry["models"], [])

    def test_failed_fetch_prunes_nothing(self):
        adapter = _StubAdapter("canary", fetch_ok=False)
        entry = _entry()
        multi._run_canary(adapter, entry, _pstate(), [], NOW)
        self.assertEqual([m["id"] for m in entry["models"]], ["m1"])


class LiveEmpty(unittest.TestCase):
    def _run(self, fetch_ok, pstate, now=NOW):
        adapter = _StubAdapter("live", fetch_ok=fetch_ok)
        entry = _entry()
        multi._run_live(adapter, entry, pstate, [], now, None,
                        {"remaining": 0})
        return entry

    def test_fetch_ok_empty_accrues_delisting_strikes(self):
        pstate = _pstate()
        entry = self._run(True, pstate)
        # One authoritative-empty sweep is one strike, not a clear:
        # the probed model survives a single glitchy response.
        self.assertEqual([m["id"] for m in entry["models"]], ["m1"])
        self.assertEqual(pstate["strikes"]["m1"][0], 1)
        # Spaced episodes reach MAX_STRIKES and the model leaves.
        self._run(True, pstate, NOW + 3600)
        entry = self._run(True, pstate, NOW + 7200)
        self.assertEqual(entry["models"], [])

    def test_failed_fetch_accrues_no_strikes(self):
        pstate = _pstate()
        entry = self._run(False, pstate)
        self.assertEqual([m["id"] for m in entry["models"]], ["m1"])
        self.assertEqual(pstate["strikes"], {})


if __name__ == "__main__":
    unittest.main()
