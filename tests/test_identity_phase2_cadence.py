"""Identity Phase 2 cadence (live audit 2026-12-23).

Phase 1 (echo match) re-stamps identity_checked_at on every ok
reverify probe, and Phase 2 due-ness keyed on identity_checked_at —
so a regularly probed Tier B/C gateway model was never stale and
the onboarding + weekly Phase 2 canary check simply never ran for
it: 28 of 34 live Tier B verified models had
identity_attempted_at=null, identity "verified" on echo alone,
which a substituting gateway can fake by echoing the requested
name. Due-ness now keys on identity_phase2_at (last conclusive
Phase 2 run), and a Phase 1 echo match never clears a Phase 2
suspect verdict inside its recheck window.
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, multi, publishers  # noqa: E402
from src.adapters.base import ProviderSpec  # noqa: E402

NOW = 1_798_050_000
DAY = 86400


def _spec():
    # tokenharbor is Tier B in config.TRUST_TIERS.
    return ProviderSpec(
        provider_id="tokenharbor", name="TokenHarbor",
        base_url="https://example.invalid/v1",
        claim_url="https://example.invalid")


class _StubAdapter:
    def __init__(self, spec, canary_answers=None):
        self.spec = spec
        self.probe_calls = []
        self.chat_calls = []
        self._canary_answers = canary_answers

    def probe(self, model_id):
        self.probe_calls.append(model_id)
        return {"outcome": "ok", "supports_tools": True,
                "measured_limits": {}, "quota": False,
                "latency_ms": 50, "echoed_model": model_id,
                "prompt_tokens": 2}

    def chat_once(self, model_id, prompt, max_tokens=64):
        self.chat_calls.append(prompt)
        if self._canary_answers:
            return self._canary_answers(prompt)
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


def _model(**kw):
    model = {
        "id": "a/b", "context_length": 0, "supports_tools": None,
        "supports_vision": None, "role_hint": "chat",
        "identity": "verified", "identity_checked_at": NOW - 3600,
        "identity_attempted_at": None, "identity_phase2_at": None,
        "identity_notes": None, "added_at": NOW - 30 * DAY,
        # Fresh last_verified: no reverify probe this sweep, so only
        # the Phase 2 stage can make chat calls.
        "last_verified": NOW - 3600,
        "last_probe_at": NOW - 3600, "last_probe_outcome": "ok",
        "probe_ok": 5, "probe_total": 5,
        "billing": {}, "tiers": [], "limits": {},
    }
    model.update(kw)
    return model


def _run(model, adapter=None):
    adapter = adapter or _StubAdapter(_spec())
    entry = {"provider_id": "tokenharbor", "models": [model]}
    pstate = {"pending": [], "strikes": {}, "snapshot_taken": True,
              "baseline_done": True, "last_canary_at": 0,
              "dead": {}, "auth_holds": {}}
    multi._run_live(
        adapter, entry, pstate,
        [{"id": model["id"], "context_length": 0,
          "supports_tools": None}],
        NOW, None, {"remaining": 3})
    return adapter, entry["models"][0]


class TestPhase2Cadence(unittest.TestCase):
    def test_phase1_verified_never_phase2_checked_is_due(self):
        # The live shape: checked_at fresh from Phase 1 echo,
        # Phase 2 never attempted. Onboarding must run.
        adapter, model = _run(_model())
        self.assertTrue(adapter.chat_calls)
        self.assertEqual(model["identity"], "verified")
        self.assertEqual(model["identity_attempted_at"], NOW)
        self.assertEqual(model["identity_phase2_at"], NOW)
        self.assertEqual(model["identity_checked_at"], NOW)

    def test_fresh_conclusive_phase2_is_not_due(self):
        adapter, _ = _run(_model(
            identity_attempted_at=NOW - 2 * DAY,
            identity_phase2_at=NOW - 2 * DAY))
        self.assertEqual(adapter.chat_calls, [])

    def test_stale_phase2_due_despite_fresh_phase1_check(self):
        adapter, model = _run(_model(
            identity_attempted_at=NOW - 8 * DAY,
            identity_phase2_at=NOW - 8 * DAY))
        self.assertTrue(adapter.chat_calls)
        self.assertEqual(model["identity_phase2_at"], NOW)

    def test_inconclusive_attempt_backs_off_a_day_then_retries(self):
        # Attempted an hour ago, never conclusive: backoff holds.
        adapter, _ = _run(_model(identity_attempted_at=NOW - 3600))
        self.assertEqual(adapter.chat_calls, [])
        # Attempted two days ago, still never conclusive: retry.
        adapter, model = _run(_model(
            identity_attempted_at=NOW - 2 * DAY))
        self.assertTrue(adapter.chat_calls)
        self.assertEqual(model["identity_phase2_at"], NOW)

    def test_phase2_suspect_gets_daily_anomaly_recheck(self):
        adapter, model = _run(_model(
            identity="suspect", identity_notes="canary answer missing",
            identity_checked_at=NOW - 2 * DAY,
            identity_attempted_at=NOW - 2 * DAY,
            identity_phase2_at=NOW - 2 * DAY))
        self.assertTrue(adapter.chat_calls)
        self.assertEqual(model["identity"], "verified")
        self.assertEqual(model["identity_phase2_at"], NOW)

    def test_phase1_echo_never_clears_fresh_phase2_suspect(self):
        entry = _model(
            identity="suspect", identity_notes="needle test failed",
            identity_checked_at=NOW - 2 * DAY,
            identity_attempted_at=NOW - 2 * DAY,
            identity_phase2_at=NOW - 2 * DAY)
        multi._apply_probe_identity(
            entry, _spec(),
            {"outcome": "ok", "echoed_model": "a/b"}, NOW)
        self.assertEqual(entry["identity"], "suspect")
        self.assertEqual(entry["identity_notes"], "needle test failed")
        self.assertEqual(entry["identity_checked_at"], NOW - 2 * DAY)

    def test_phase1_echo_clears_suspect_after_recheck_window(self):
        entry = _model(
            identity="suspect", identity_notes="needle test failed",
            identity_checked_at=NOW - 8 * DAY,
            identity_attempted_at=NOW - 8 * DAY,
            identity_phase2_at=NOW - 8 * DAY)
        multi._apply_probe_identity(
            entry, _spec(),
            {"outcome": "ok", "echoed_model": "a/b"}, NOW)
        self.assertEqual(entry["identity"], "verified")
        self.assertIsNone(entry["identity_notes"])

    def test_phase1_suspect_still_demotes_phase2_verified(self):
        entry = _model(
            identity_attempted_at=NOW - DAY,
            identity_phase2_at=NOW - DAY)
        multi._apply_probe_identity(
            entry, _spec(),
            {"outcome": "ok", "echoed_model": "cheap/other"}, NOW)
        self.assertEqual(entry["identity"], "suspect")
        self.assertEqual(entry["identity_checked_at"], NOW)


class TestPhase2AtPublishAudit(unittest.TestCase):
    def _catalog(self):
        return {
            "generated_at": NOW,
            "provider_models": [],
            "keyless_endpoints": [],
            "providers": [],
            "daily_free_chain": [],
            "infra_catalog": [],
            "providers_catalog": [{
                "provider_id": "tokenharbor", "name": "TokenHarbor",
                "base_url": "https://example.invalid/v1",
                "trust_tier": "B", "access_section": "truly_free",
                "requires_key": True,
                "claim_url": "https://example.invalid",
                "verification_status": "live_probed",
                "last_discovery_at": NOW,
                "last_probe_at": NOW, "last_probe_outcome": "ok",
                "last_probe_ok_at": NOW,
                "models": [{
                    "id": "a/b", "canonical_id": "b", "is_alias": False,
                    "canonical_siblings": [], "context_length": 0,
                    "supports_tools": None, "supports_vision": None,
                    "upstream_listed": None, "upstream_delisted_since": None, "role_hint": "chat",
                    "category": config.CATEGORY_LLM_API,
                    "billing": {"offer_type": "free_tier",
                                "requires_card": False,
                                "requires_deposit": False},
                    "tiers": [], "limits": {},
                    "identity": "verified",
                    "identity_checked_at": NOW,
                    "identity_attempted_at": NOW,
                    "identity_phase2_at": NOW,
                    "identity_notes": None,
                    "added_at": NOW - DAY, "last_verified": NOW,
                    "latency_ms": 50, "latency_measured_at": NOW,
                    "latency_samples": [50], "probe_ok": 1,
                    "probe_total": 1, "last_probe_at": NOW,
                    "last_probe_outcome": "ok", "free": True,
                    "price_micros": 0, "success_rate": 1.0,
                    "latency_p50_ms": 50, "samples": 1,
                }],
            }],
        }

    def test_valid_shape_passes(self):
        self.assertEqual(
            publishers.audit_catalog(self._catalog()), [])

    def test_absent_phase2_at_rejected(self):
        catalog = self._catalog()
        del catalog["providers_catalog"][0]["models"][0][
            "identity_phase2_at"]
        problems = publishers.audit_catalog(catalog)
        self.assertTrue(any("identity_phase2_at absent" in p
                            for p in problems), problems)

    def test_phase2_after_last_attempt_rejected(self):
        catalog = self._catalog()
        model = catalog["providers_catalog"][0]["models"][0]
        model["identity_attempted_at"] = NOW - DAY
        problems = publishers.audit_catalog(catalog)
        self.assertTrue(any("after last identity attempt" in p
                            for p in problems), problems)

    def test_bad_phase2_at_rejected(self):
        catalog = copy.deepcopy(self._catalog())
        catalog["providers_catalog"][0]["models"][0][
            "identity_phase2_at"] = "yesterday"
        problems = publishers.audit_catalog(catalog)
        self.assertTrue(any("bad identity_phase2_at" in p
                            for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
