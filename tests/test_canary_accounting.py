"""Canary probe accounting + Cloudflare stated-task filter (2026-12-19).

Live audit: cloudflare 38 + gemini 5 models published live_probed with
health/latency 0 — canary probes recorded no latency, no counters, and
failed attempts stamped nothing. Cloudflare discovery also published
embedding/STT/translation/guard models as chat because the name filter
missed them while the payload states task.name. Both pinned here.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi  # noqa: E402
from src.adapters.base import ProviderSpec  # noqa: E402
from src.adapters.wave1 import CloudflareAdapter  # noqa: E402

NOW = 1797658712


def _spec(pid="gemini"):
    return ProviderSpec(
        provider_id=pid, name=pid, base_url="https://example.invalid/v1",
        claim_url="https://example.invalid", key_env="X_API_KEY",
        probe_mode="canary", canary_limit=2,
    )


class _StubAdapter:
    def __init__(self, spec, outcomes):
        self.spec = spec
        self._outcomes = outcomes
        self.probe_calls = []
        # Empty discovery in these tests means the fetch failed;
        # authoritative-empty (200, zero free) is pinned in
        # test_empty_discovery_authoritative.py.
        self.discovery_fetch_ok = False

    def probe(self, model_id):
        self.probe_calls.append(model_id)
        outcome = self._outcomes.get(model_id, "ok")
        return {"outcome": outcome, "supports_tools": None,
                "measured_limits": {}, "quota": False,
                "latency_ms": 123 if outcome == "ok" else None,
                "echoed_model": model_id, "prompt_tokens": 2}


def _discovered(*ids):
    return [{"id": mid, "context_length": 0, "supports_tools": None}
            for mid in ids]


def _pstate():
    return {"pending": [], "strikes": {}, "snapshot_taken": False,
            "baseline_done": False, "last_canary_at": 0,
            "canary_cursor": 0}


class CanaryAccounting(unittest.TestCase):
    def test_ok_canary_records_latency_counters_stamp(self):
        adapter = _StubAdapter(_spec(), {})
        entry = {"provider_id": "gemini", "models": []}
        multi._run_canary(adapter, entry, _pstate(),
                          _discovered("a-model", "b-model", "c-model"), NOW)
        by_id = {m["id"]: m for m in entry["models"]}
        probed = by_id[adapter.probe_calls[0]]
        self.assertEqual(probed["last_probe_at"], NOW)
        self.assertEqual(probed["last_probe_outcome"], "ok")
        self.assertEqual(probed["latency_ms"], 123)
        self.assertEqual(probed["latency_samples"], [123])
        self.assertEqual((probed["probe_ok"], probed["probe_total"]), (1, 1))
        for mid, model in by_id.items():
            if mid != adapter.probe_calls[0]:
                self.assertIsNone(model["last_probe_at"])

    def test_failed_attempt_stamps_and_counts(self):
        adapter = _StubAdapter(_spec(), {"a-model": "transient"})
        entry = {"provider_id": "gemini", "models": []}
        multi._run_canary(adapter, entry, _pstate(),
                          _discovered("a-model", "b-model"), NOW)
        by_id = {m["id"]: m for m in entry["models"]}
        self.assertEqual(by_id["a-model"]["last_probe_outcome"], "transient")
        self.assertEqual(by_id["a-model"]["probe_total"], 1)
        self.assertEqual(by_id["a-model"]["probe_ok"], 0)
        self.assertEqual(by_id["b-model"]["last_probe_outcome"], "ok")

    def test_all_unhealthy_stamps_existing_entry(self):
        adapter = _StubAdapter(
            _spec(), {"a-model": "dead", "b-model": "transient"})
        entry = {"provider_id": "gemini", "models": [
            {"id": "a-model", "probe_ok": 1, "probe_total": 1},
            {"id": "b-model", "probe_ok": 0, "probe_total": 0},
        ]}
        pstate = _pstate()
        multi._run_canary(adapter, entry, pstate,
                          _discovered("a-model", "b-model"), NOW)
        by_id = {m["id"]: m for m in entry["models"]}
        self.assertEqual(by_id["a-model"]["last_probe_outcome"], "dead")
        self.assertEqual(by_id["a-model"]["probe_total"], 2)
        self.assertEqual(by_id["b-model"]["last_probe_outcome"], "transient")
        self.assertEqual(pstate["last_canary_at"], NOW)

    def test_rotation_spreads_canary(self):
        adapter = _StubAdapter(_spec(), {})
        pstate = _pstate()
        firsts = []
        for day in range(3):
            entry = {"provider_id": "gemini", "models": []}
            pstate["last_canary_at"] = 0
            before = len(adapter.probe_calls)
            multi._run_canary(
                adapter, entry, pstate,
                _discovered("a-model", "b-model", "c-model"),
                NOW + day * 86400)
            firsts.append(adapter.probe_calls[before])
        self.assertEqual(firsts, ["a-model", "b-model", "c-model"])

    def test_preferred_canary_does_not_rotate(self):
        adapter = _StubAdapter(_spec("cloudflare"), {})
        entry = {"provider_id": "cloudflare", "models": []}
        multi._run_canary(
            adapter, entry, _pstate(),
            _discovered("@cf/a/z-model",
                        "@cf/mistral/mistral-7b-instruct-v0.2-lora"), NOW)
        self.assertEqual(
            adapter.probe_calls,
            ["@cf/mistral/mistral-7b-instruct-v0.2-lora"])


    def test_undiscovered_models_pruned_before_canary_due(self):
        adapter = _StubAdapter(_spec("cloudflare"), {})
        entry = {"provider_id": "cloudflare", "models": [
            {"id": "@cf/baai/bge-m3"},
            {"id": "@cf/meta/llama-3.3-70b-instruct-fp8-fast"},
        ]}
        pstate = _pstate()
        pstate["last_canary_at"] = NOW  # not due
        multi._run_canary(
            adapter, entry, pstate,
            _discovered("@cf/meta/llama-3.3-70b-instruct-fp8-fast"), NOW)
        self.assertEqual(
            [m["id"] for m in entry["models"]],
            ["@cf/meta/llama-3.3-70b-instruct-fp8-fast"])
        self.assertEqual(adapter.probe_calls, [])

    def test_empty_discovery_prunes_nothing(self):
        adapter = _StubAdapter(_spec("cloudflare"), {})
        entry = {"provider_id": "cloudflare",
                 "models": [{"id": "@cf/baai/bge-m3"}]}
        pstate = _pstate()
        pstate["last_canary_at"] = NOW
        multi._run_canary(adapter, entry, pstate, [], NOW)
        self.assertEqual(len(entry["models"]), 1)


class CloudflareTaskFilter(unittest.TestCase):
    def _discover(self, result):
        with mock.patch.dict(os.environ, {
            "CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_ACCOUNT_ID": "acc",
        }):
            adapter = CloudflareAdapter()
        payload = {"success": True, "result": result}
        with mock.patch.object(adapter, "get_json",
                               return_value=(200, payload)):
            return [m["id"] for m in adapter.discover()]

    def test_stated_task_decides(self):
        ids = self._discover([
            {"name": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
             "task": {"name": "Text Generation"}},
            {"name": "@cf/baai/bge-m3",
             "task": {"name": "Text Embeddings"}},
            {"name": "@cf/deepgram/nova-3",
             "task": {"name": "Automatic Speech Recognition"}},
            {"name": "@cf/meta/m2m100-1.2b",
             "task": {"name": "Translation"}},
            {"name": "@cf/meta/llama-guard-3-8b",
             "task": {"name": "Text Classification"}},
        ])
        self.assertEqual(ids, ["@cf/meta/llama-3.3-70b-instruct-fp8-fast"])

    def test_require_workers_paid_dropped(self):
        ids = self._discover([
            {"name": "@cf/a/free-model",
             "task": {"name": "Text Generation"},
             "properties": [{"property_id": "require_workers_paid",
                             "value": "false"}]},
            {"name": "@cf/a/paid-model",
             "task": {"name": "Text Generation"},
             "properties": [{"property_id": "require_workers_paid",
                             "value": "true"}]},
        ])
        self.assertEqual(ids, ["@cf/a/free-model"])

    def test_missing_task_falls_back_to_name_filter(self):
        ids = self._discover([
            {"name": "@cf/meta/llama-3.1-8b-instruct"},
            {"name": "@cf/microsoft/resnet-50"},
        ])
        self.assertEqual(ids, ["@cf/meta/llama-3.1-8b-instruct"])


if __name__ == "__main__":
    unittest.main()
