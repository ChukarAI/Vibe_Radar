"""Canary per-model honesty (2026-12-21 live audit).

The canary rebuild stamped EVERY discovered model
identity=verified, identity_checked_at=last_verified=now while
probing one model per provider per day: cloudflare 21 + gemini 3
models published a fresh last_verified with no probe stamp and
counters 0/0, and gemini-3.1-flash-lite claimed last_verified a
day after its only probe — against the README contract that
never-probed models keep null/0. A healthy canary proves the
provider answers (whole catalog publishes); per-model identity
and last_verified are that model's own probe evidence only.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, multi, publishers  # noqa: E402
from src.adapters.base import ProviderSpec  # noqa: E402

NOW = 1797885277
DAY = 86400


def _spec(pid="gemini"):
    return ProviderSpec(
        provider_id=pid, name=pid, base_url="https://example.invalid/v1",
        claim_url="https://example.invalid", key_env="X_API_KEY",
        probe_mode="canary", canary_limit=2,
    )


class _StubAdapter:
    def __init__(self, spec):
        self.spec = spec
        self.probe_calls = []

    def probe(self, model_id):
        self.probe_calls.append(model_id)
        return {"outcome": "ok", "supports_tools": None,
                "measured_limits": {}, "quota": False,
                "latency_ms": 123, "echoed_model": model_id,
                "prompt_tokens": 2}


def _discovered(*ids):
    return [{"id": mid, "context_length": 0, "supports_tools": None}
            for mid in ids]


def _pstate():
    return {"pending": [], "strikes": {}, "snapshot_taken": False,
            "baseline_done": False, "last_canary_at": 0,
            "canary_cursor": 0}


class CanaryRebuildHonesty(unittest.TestCase):
    def test_unprobed_models_claim_no_verification(self):
        adapter = _StubAdapter(_spec())
        entry = {"provider_id": "gemini", "models": []}
        multi._run_canary(adapter, entry, _pstate(),
                          _discovered("a-model", "b-model", "c-model"),
                          NOW)
        self.assertEqual(entry["verification_status"], "live_probed")
        by_id = {m["id"]: m for m in entry["models"]}
        probed = by_id[adapter.probe_calls[0]]
        self.assertEqual(probed["identity"], "verified")
        self.assertEqual(probed["identity_checked_at"], NOW)
        self.assertEqual(probed["last_verified"], NOW)
        for mid, model in by_id.items():
            if mid == adapter.probe_calls[0]:
                continue
            self.assertEqual(model["identity"], "unknown", mid)
            self.assertIsNone(model["identity_checked_at"], mid)
            self.assertIsNone(model["last_verified"], mid)
            self.assertIsNone(model["last_probe_at"], mid)

    def test_unprobed_models_carry_old_verdict_and_timestamp(self):
        adapter = _StubAdapter(_spec("cloudflare"))
        old = {
            "id": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
            "added_at": NOW - 30 * DAY,
            "identity": "verified",
            "identity_checked_at": NOW - 9 * DAY,
            "identity_attempted_at": NOW - 9 * DAY,
            "identity_notes": None,
            "last_verified": NOW - 9 * DAY,
            "last_probe_at": NOW - 9 * DAY,
            "last_probe_outcome": "ok",
            "probe_ok": 1, "probe_total": 1,
        }
        entry = {"provider_id": "cloudflare", "models": [old]}
        multi._run_canary(
            adapter, entry, _pstate(),
            _discovered("@cf/meta/llama-3.3-70b-instruct-fp8-fast",
                        "@cf/mistral/mistral-7b-instruct-v0.2-lora"),
            NOW)
        by_id = {m["id"]: m for m in entry["models"]}
        carried = by_id["@cf/meta/llama-3.3-70b-instruct-fp8-fast"]
        # Not probed today: verdict survives with its OLD timestamp,
        # never refreshed to the canary time.
        self.assertEqual(carried["identity"], "verified")
        self.assertEqual(carried["identity_checked_at"], NOW - 9 * DAY)
        self.assertEqual(carried["last_verified"], NOW - 9 * DAY)
        canary = by_id["@cf/mistral/mistral-7b-instruct-v0.2-lora"]
        self.assertEqual(canary["last_verified"], NOW)

    def test_catalog_only_sync_keeps_old_identity_evidence(self):
        adapter = _StubAdapter(_spec("bazaarlink"))
        entry = {"provider_id": "bazaarlink", "models": [{
            "id": "beam-contributor", "added_at": NOW - DAY,
            "identity": "suspect",
            "identity_checked_at": NOW - DAY,
            "identity_attempted_at": NOW - DAY,
            "identity_notes": "echo mismatch",
            "last_verified": NOW - DAY,
            "last_probe_at": NOW - DAY,
            "last_probe_outcome": "ok",
            "probe_ok": 2, "probe_total": 2,
        }]}
        multi._run_catalog_only(
            adapter, entry, _discovered("beam-contributor"), NOW)
        model = entry["models"][0]
        self.assertEqual(model["identity"], "suspect")
        self.assertEqual(model["identity_checked_at"], NOW - DAY)
        self.assertEqual(model["last_verified"], NOW - DAY)


class RepairProbeClaims(unittest.TestCase):
    def test_blanket_stamp_shape_returns_to_unknown(self):
        # Live cloudflare/gemini unprobed shape.
        m = {"identity": "verified", "identity_checked_at": NOW,
             "last_verified": NOW, "last_probe_at": None,
             "last_probe_outcome": None, "probe_ok": 0,
             "probe_total": 0}
        repaired = publishers._repair_probe_claims(m)
        self.assertEqual(repaired, {"identity": "unknown",
                                    "identity_checked_at": None,
                                    "last_verified": None})

    def test_last_verified_after_probe_clamps_to_probe(self):
        # Live gemini-3.1-flash-lite shape.
        m = {"identity": "verified", "identity_checked_at": NOW,
             "last_verified": NOW, "last_probe_at": NOW - DAY,
             "last_probe_outcome": "ok", "probe_ok": 1,
             "probe_total": 1}
        repaired = publishers._repair_probe_claims(m)
        self.assertEqual(repaired["last_verified"], NOW - DAY)
        self.assertEqual(repaired["identity_checked_at"], NOW - DAY)
        self.assertEqual(repaired["identity"], "verified")

    def test_last_verified_after_failed_probe_drops(self):
        m = {"identity": "verified", "identity_checked_at": NOW - DAY,
             "last_verified": NOW, "last_probe_at": NOW - 3600,
             "last_probe_outcome": "transient", "probe_ok": 1,
             "probe_total": 2}
        repaired = publishers._repair_probe_claims(m)
        self.assertIsNone(repaired["last_verified"])
        self.assertEqual(repaired["identity_checked_at"], NOW - DAY)

    def test_honest_shapes_untouched(self):
        legit = {"identity": "verified",
                 "identity_checked_at": NOW - DAY,
                 "last_verified": NOW - DAY,
                 "last_probe_at": NOW - DAY,
                 "last_probe_outcome": "ok", "probe_ok": 3,
                 "probe_total": 4}
        self.assertEqual(publishers._repair_probe_claims(legit),
                         {"identity": "verified",
                          "identity_checked_at": NOW - DAY,
                          "last_verified": NOW - DAY})
        # TokenRouter pre-stamp shape: suspect, checked != verified.
        prestamp = {"identity": "suspect",
                    "identity_checked_at": NOW - 10 * DAY,
                    "last_verified": NOW - 9 * DAY,
                    "last_probe_at": None, "last_probe_outcome": None,
                    "probe_ok": 0, "probe_total": 0}
        self.assertEqual(publishers._repair_probe_claims(prestamp),
                         {"identity": "suspect",
                          "identity_checked_at": NOW - 10 * DAY,
                          "last_verified": NOW - 9 * DAY})


class PublishRepairAndAudit(unittest.TestCase):
    def _write(self, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(catalog, {})
            return json.loads((docs / "catalog.json").read_text())

    def _catalog(self):
        return {
            "provider_models": [],
            "keyless_endpoints": [],
            "providers_catalog": [{
                "provider_id": "cloudflare", "name": "Cloudflare",
                "base_url": "https://example.invalid/v1",
                "claim_url": "https://example.invalid",
                "access_section": "truly_free",
                "verification_status": "live_probed",
                "models": [
                    {"id": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
                     "identity": "verified",
                     "identity_checked_at": NOW,
                     "last_verified": NOW,
                     "last_probe_at": None,
                     "last_probe_outcome": None,
                     "probe_ok": 0, "probe_total": 0,
                     "added_at": NOW - DAY},
                    {"id": "@cf/mistral/mistral-7b-instruct-v0.2-lora",
                     "identity": "verified",
                     "identity_checked_at": NOW,
                     "last_verified": NOW,
                     "last_probe_at": NOW,
                     "last_probe_outcome": "ok",
                     "probe_ok": 1, "probe_total": 1,
                     "added_at": NOW - DAY},
                ],
            }],
        }

    def test_write_catalog_repairs_persisted_blanket_stamp(self):
        out = self._write(self._catalog())
        models = {m["id"]: m
                  for m in out["providers_catalog"][0]["models"]}
        unprobed = models["@cf/meta/llama-3.3-70b-instruct-fp8-fast"]
        self.assertEqual(unprobed["identity"], "unknown")
        self.assertIsNone(unprobed["identity_checked_at"])
        self.assertIsNone(unprobed["last_verified"])
        canary = models["@cf/mistral/mistral-7b-instruct-v0.2-lora"]
        self.assertEqual(canary["identity"], "verified")
        self.assertEqual(canary["last_verified"], NOW)
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_audit_rejects_blanket_stamp_shape(self):
        out = self._write(self._catalog())
        model = out["providers_catalog"][0]["models"][0]
        model.update({"identity": "verified",
                      "identity_checked_at": NOW,
                      "last_verified": NOW})
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("canary blanket stamp" in p
                            for p in problems), problems)
        model.update({"last_probe_at": NOW - DAY,
                      "last_probe_outcome": "ok",
                      "probe_ok": 1, "probe_total": 1})
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("after last probe" in p
                            for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
