"""Identity Phase 2 budget fairness across gateways (live audit
2026-12-24).

The shared Phase 2 budget (3 checks/sweep) was spent inline while
each adapter ran, so registry order decided who got checked: early
gateways' daily suspect rechecks (Requesty 3 suspects, Kilo 6)
repeatedly ate every slot, while late-registry gateways
(NaraRouter 2 models, APMix 1) had identity_attempted_at=null —
never attempted at all — and Kenari models sat on inconclusive
attempts 130h old. Candidates now defer to a sweep-wide pool that
run_adapters executes oldest-first across every gateway
(never-checked first), so no gateway starves behind another's
suspect queue.
"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import multi  # noqa: E402
from src.adapters.base import ProviderSpec  # noqa: E402

DAY = 86400


def _spec(provider_id):
    # Unknown provider ids default to Tier B in config.TRUST_TIERS.
    return ProviderSpec(
        provider_id=provider_id, name=provider_id,
        base_url="https://example.invalid/v1",
        claim_url="https://example.invalid")


class _StubAdapter:
    def __init__(self, provider_id, model_ids):
        self.spec = _spec(provider_id)
        self._model_ids = model_ids
        self.discovery_fetch_ok = True
        self.chat_models = []

    def configured(self):
        return True

    def discover(self):
        return [{"id": mid, "context_length": 0,
                 "supports_tools": None} for mid in self._model_ids]

    def probe(self, model_id):
        return {"outcome": "ok", "supports_tools": True,
                "measured_limits": {}, "quota": False,
                "latency_ms": 50, "echoed_model": model_id,
                "prompt_tokens": 2}

    def chat_once(self, model_id, prompt, max_tokens=64):
        self.chat_models.append(model_id)
        if "17 + 25" in prompt:
            text = "42"
        elif "8 * 7" in prompt:
            text = "56"
        elif "100 - 37" in prompt:
            text = "63"
        elif "Red Planet" in prompt:
            text = "Mars"
        elif "chemical symbol for gold" in prompt:
            text = "Au"
        elif "photosynthesis" in prompt:
            text = "carbon dioxide"
        elif "passcode" in prompt:
            text = "ZEBRA-417"
        else:
            text = "The sky is blue because of Rayleigh scattering."
        return "ok", text, max(1, len(prompt) // 4), model_id


def _model(model_id, now, **kw):
    model = {
        "id": model_id, "context_length": 0, "supports_tools": None,
        "supports_vision": None, "role_hint": "chat",
        "identity": "verified", "identity_checked_at": now - 3600,
        "identity_attempted_at": None, "identity_phase2_at": None,
        "identity_notes": None, "added_at": now - 30 * DAY,
        "last_verified": now - 3600,
        "last_probe_at": now - 3600, "last_probe_outcome": "ok",
        "probe_ok": 5, "probe_total": 5,
        "billing": {}, "tiers": [], "limits": {},
    }
    model.update(kw)
    return model


class TestIdentityBudgetFairness(unittest.TestCase):
    def test_never_attempted_late_gateway_beats_suspect_queue(self):
        now = int(time.time())
        # Early-registry gateway: 3 suspects, daily recheck due.
        early_models = [
            _model(f"early/s{i}", now, identity="suspect",
                   identity_attempted_at=now - 2 * DAY,
                   identity_phase2_at=now - 2 * DAY)
            for i in range(3)]
        # Late-registry gateway: 2 models, Phase 2 never attempted.
        late_models = [_model("late/a", now), _model("late/b", now)]
        early = _StubAdapter("earlygw", [m["id"] for m in early_models])
        late = _StubAdapter("lategw", [m["id"] for m in late_models])
        catalog = {"providers_catalog": [
            {"provider_id": "earlygw", "models": early_models},
            {"provider_id": "lategw", "models": late_models},
        ], "keyless_endpoints": []}
        with mock.patch.object(multi, "build_adapters",
                               return_value=[early, late]):
            summary = multi.run_adapters({}, catalog)
        # Budget is 3: both never-attempted late models run, plus
        # exactly one early suspect — registry order alone would
        # have spent all 3 on the suspect queue.
        self.assertEqual(sorted(set(late.chat_models)),
                         ["late/a", "late/b"])
        self.assertEqual(len(set(early.chat_models)), 1)
        for model in late_models:
            self.assertIsNotNone(model["identity_attempted_at"])
            self.assertIsNotNone(model["identity_phase2_at"])
        # Summary identity counts reflect the pool execution.
        self.assertEqual(summary["lategw"]["identity"]["verified"], 2)

    def test_pool_defers_execution_out_of_run_live(self):
        now = int(time.time())
        model = _model("a/b", now)
        adapter = _StubAdapter("tokenharbor", ["a/b"])
        entry = {"provider_id": "tokenharbor", "models": [model]}
        pstate = {"pending": [], "strikes": {}, "snapshot_taken": True,
                  "baseline_done": True, "last_canary_at": 0,
                  "dead": {}, "auth_holds": {}}
        budget = {"remaining": 3, "pool": []}
        multi._run_live(adapter, entry, pstate,
                        [{"id": "a/b", "context_length": 0,
                          "supports_tools": None}],
                        now, None, budget)
        self.assertEqual(adapter.chat_models, [])
        self.assertEqual(len(budget["pool"]), 1)
        self.assertEqual(budget["remaining"], 3)


if __name__ == "__main__":
    unittest.main()
