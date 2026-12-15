"""LLM7 fix tests (2026-12-16): turbo-only discovery marker and the
drain dead-memory that stops gated models starving the probe cap.

Live finding behind this: LLM7 /models grew tier+pricing fields; the
accept-all marker admitted 93 models (89 paid), the drain probed the
same 6 alphabetically-first gated models every sweep (dead outcomes
re-entered via new_ids), and the 4 free turbo models never got probed.
LLM7 published 0 for weeks."""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, multi  # noqa: E402
from src.adapters.base import ProviderSpec  # noqa: E402
from src.adapters.wave1 import Llm7Adapter  # noqa: E402

NOW = int(time.time())


def _raw(mid, tier, model_type="chat", **kw):
    raw = {"id": mid, "tier": tier, "model_type": model_type}
    raw.update(kw)
    return raw


class TestLlm7Marker(unittest.TestCase):
    def test_discovery_is_turbo_chat_only(self):
        adapter = Llm7Adapter()
        payload = {"data": [
            _raw("gemma4:31b", "turbo",
                 context_window={"tokens": 262144, "chars": None},
                 tools_calling=True),
            _raw("gpt-oss:20b", "turbo", tools_calling=False),
            _raw("claude-opus-4-8", "pro"),
            _raw("gpt-oss:120b", "pro"),          # usage_based_only=False but pro
            _raw("some-image", "turbo", model_type="image"),
            _raw("no-tier-model", None),
            {"tier": "turbo", "model_type": "chat"},  # no id
        ]}
        with mock.patch.object(adapter, "get_json", return_value=(200, payload)):
            discovered = adapter.discover()
        self.assertEqual([m["id"] for m in discovered],
                         ["gemma4:31b", "gpt-oss:20b"])
        self.assertEqual(discovered[0]["context_length"], 262144)
        self.assertIs(discovered[0]["supports_tools"], True)
        self.assertIs(discovered[1]["supports_tools"], False)


class _KeylessStub:
    """Keyless adapter stub: gated/* probes auth (401/402 gate), the rest ok."""
    keys = []

    def __init__(self, spec):
        self.spec = spec
        self.probe_calls = []
        self.chat_calls = []

    def probe(self, model_id):
        self.probe_calls.append(model_id)
        outcome = "auth" if model_id.startswith("gated/") else "ok"
        return {"outcome": outcome, "supports_tools": None,
                "measured_limits": {}, "quota": False, "latency_ms": 5,
                "echoed_model": model_id if outcome == "ok" else None,
                "prompt_tokens": 2 if outcome == "ok" else None}

    def chat_once(self, model_id, prompt, max_tokens=64):
        self.chat_calls.append(prompt)
        return "transient", "", None, None


def _spec():
    return ProviderSpec(provider_id="llm7", name="LLM7",
                        base_url="https://example.invalid/v1",
                        claim_url="https://example.invalid",
                        requires_key=False)


def _pstate():
    return {"pending": [], "strikes": {}, "snapshot_taken": False,
            "baseline_done": False, "last_canary_at": 0}


class TestDrainDeadMemory(unittest.TestCase):
    def test_gated_models_do_not_starve_the_drain(self):
        # 8 gated models sort ahead of the one open model; cap is 6.
        adapter = _KeylessStub(_spec())
        entry = {"provider_id": "llm7", "models": []}
        pstate = _pstate()
        discovered = (
            [{"id": f"gated/m{i}", "context_length": 0, "supports_tools": None}
             for i in range(8)]
            + [{"id": "open/model", "context_length": 0, "supports_tools": None}]
        )
        # Sweep 1: cap spent on the first 6 gated models, nothing publishes.
        multi._run_live(adapter, entry, pstate, discovered, NOW, None,
                        {"remaining": 0})
        self.assertEqual(len(adapter.probe_calls), config.MAX_NEW_PROBES_PER_PROVIDER)
        self.assertEqual(entry["models"], [])
        # Sweep 2: the 6 dead models are remembered, so the drain reaches
        # the remaining gated pair AND the open model.
        adapter.probe_calls.clear()
        multi._run_live(adapter, entry, pstate, discovered, NOW + 3600, None,
                        {"remaining": 0})
        self.assertEqual(sorted(adapter.probe_calls),
                         ["gated/m6", "gated/m7", "open/model"])
        self.assertEqual([m["id"] for m in entry["models"]], ["open/model"])
        self.assertEqual(pstate["pending"], [])

    def test_dead_models_eligible_again_after_ttl(self):
        adapter = _KeylessStub(_spec())
        entry = {"provider_id": "llm7", "models": []}
        pstate = _pstate()
        discovered = [{"id": "gated/m0", "context_length": 0,
                       "supports_tools": None}]
        multi._run_live(adapter, entry, pstate, discovered, NOW, None,
                        {"remaining": 0})
        self.assertEqual(adapter.probe_calls, ["gated/m0"])
        # Within the TTL: not re-probed.
        adapter.probe_calls.clear()
        multi._run_live(adapter, entry, pstate, discovered, NOW + 3600, None,
                        {"remaining": 0})
        self.assertEqual(adapter.probe_calls, [])
        # After the TTL: probed again (a gate may have opened).
        multi._run_live(adapter, entry, pstate, discovered,
                        NOW + multi._DEAD_TTL_SECS + 1, None, {"remaining": 0})
        self.assertEqual(adapter.probe_calls, ["gated/m0"])

    def test_dead_record_pruned_when_delisted(self):
        adapter = _KeylessStub(_spec())
        entry = {"provider_id": "llm7", "models": []}
        pstate = _pstate()
        pstate["dead"] = {"gone/model": NOW, "gated/m0": NOW}
        discovered = [{"id": "gated/m0", "context_length": 0,
                       "supports_tools": None}]
        multi._run_live(adapter, entry, pstate, discovered, NOW + 60, None,
                        {"remaining": 0})
        self.assertNotIn("gone/model", pstate["dead"])
        self.assertIn("gated/m0", pstate["dead"])


if __name__ == "__main__":
    unittest.main()
