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

    def test_pending_failure_keeps_published_ok_stamp(self):
        # 2026-12-21 live audit: drain probes of pending models
        # stamped nvidia/nararouter dead and tokenharbor auth while
        # every published model was ok.
        for outcome in ("dead", "auth", "transient"):
            entry = {"last_probe_at": 50, "last_probe_outcome": "ok",
                     "last_probe_ok_at": 50,
                     "models": [{"id": "published"}]}
            multi._stamp_provider_probe(
                entry, _Adapter(), _probe(outcome), 100)
            self.assertEqual(entry["last_probe_at"], 50, outcome)
            self.assertEqual(entry["last_probe_outcome"], "ok", outcome)

    def test_pending_failure_stamps_when_nothing_published(self):
        entry = {"models": []}
        multi._stamp_provider_probe(
            entry, _Adapter(), _probe("dead"), 100)
        self.assertEqual(entry["last_probe_outcome"], "dead")
        self.assertIsNone(entry["last_probe_ok_at"])

    def test_fresh_ok_wins_over_later_failure_until_stale(self):
        # SEA-LION/NVIDIA 2026-12-21: listed model answered ok,
        # then a delisted/transient failure overwrote the provider
        # outcome in the same and following sweeps.
        entry = {"models": [{"id": "published"}]}
        multi._stamp_provider_probe(entry, _Adapter(), _probe("ok"), 100)
        multi._stamp_provider_probe(
            entry, _Adapter(), _probe("auth"), 100)
        self.assertEqual(entry["last_probe_outcome"], "ok")
        multi._stamp_provider_probe(
            entry, _Adapter(), _probe("auth"), 200)
        self.assertEqual(entry["last_probe_outcome"], "ok")
        # Once ok evidence ages out, the failure stamps honestly.
        multi._stamp_provider_probe(
            entry, _Adapter(), _probe("auth"), 100 + 90000)
        self.assertEqual(entry["last_probe_outcome"], "auth")
        self.assertEqual(entry["last_probe_ok_at"], 100)

    def test_account_gate_stamps_when_nothing_published(self):
        entry = {"models": []}
        multi._stamp_provider_probe(
            entry, _Adapter(),
            _probe("transient",
                   "Free models are not available to this account yet"),
            100)
        self.assertEqual(entry["last_probe_outcome"], "account_gated")
        self.assertIsNone(entry["last_probe_ok_at"])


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
        # Latest stamp is one transient 50s after a sibling ok: the
        # derived provider stamp answers "is it answering" (ok), the
        # per-model stamp carries the failure. Verbatim latest-stamp
        # derivation failed sweep 50817992912's own audit.
        self.assertEqual(_provider_health_stamp(provider), {
            "last_probe_at": 100, "last_probe_outcome": "ok",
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

    def test_pending_failure_stamp_repairs_to_ok(self):
        # Persisted shape from the 2026-12-21 live catalog: provider
        # dead at 200, published model ok at 100, no model stamp at
        # or after 200.
        provider = {
            "last_probe_at": 200, "last_probe_outcome": "dead",
            "last_probe_ok_at": 100,
            "models": [{"id": "m", "last_probe_at": 100,
                        "last_probe_outcome": "ok",
                        "last_verified": 100}],
        }
        self.assertEqual(_provider_health_stamp(provider), {
            "last_probe_at": 100, "last_probe_outcome": "ok",
            "last_probe_ok_at": 100})

    def test_delisted_failure_stamp_repairs_to_ok(self):
        # SEA-LION shape: delisted model auths every sweep beside
        # its ok sibling; the auth stays on the model stamp, the
        # provider stamp answers "is the provider answering".
        provider = {
            "last_probe_at": 200, "last_probe_outcome": "auth",
            "last_probe_ok_at": 100,
            "models": [
                {"id": "delisted", "last_probe_at": 200,
                 "last_probe_outcome": "auth", "last_verified": None},
                {"id": "live", "last_probe_at": 100,
                 "last_probe_outcome": "ok", "last_verified": 100}],
        }
        self.assertEqual(_provider_health_stamp(provider), {
            "last_probe_at": 100, "last_probe_outcome": "ok",
            "last_probe_ok_at": 100})

    def test_same_sweep_ok_failure_stamp_repairs_to_ok(self):
        provider = {
            "last_probe_at": 200, "last_probe_outcome": "auth",
            "last_probe_ok_at": 200,
            "models": [
                {"id": "delisted", "last_probe_at": 200,
                 "last_probe_outcome": "auth", "last_verified": None},
                {"id": "live", "last_probe_at": 200,
                 "last_probe_outcome": "ok", "last_verified": 200}],
        }
        self.assertEqual(_provider_health_stamp(provider), {
            "last_probe_at": 200, "last_probe_outcome": "ok",
            "last_probe_ok_at": 200})

    def test_stale_ok_failure_stamp_not_repaired(self):
        provider = {
            "last_probe_at": 100 + 90000,
            "last_probe_outcome": "dead", "last_probe_ok_at": 100,
            "models": [{"id": "m", "last_probe_at": 100,
                        "last_probe_outcome": "ok",
                        "last_verified": 100}],
        }
        self.assertEqual(
            _provider_health_stamp(provider)["last_probe_outcome"],
            "dead")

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

    def test_pending_failure_stamp_fails_audit(self):
        provider = _provider(
            last_probe_at=200, last_probe_outcome="dead",
            last_probe_ok_at=100,
            models=[{"id": "m", "canonical_id": "m", "is_alias": False,
                     "canonical_siblings": [], "free": True,
                     "price_micros": 0, "context_length": 0,
                     "supports_tools": None, "supports_vision": None,
                     "upstream_listed": None, "identity": "verified",
                     "role_hint": "chat", "last_probe_at": 100,
                     "last_probe_outcome": "ok"}])
        problems = audit_catalog(_catalog_with_provider(provider))
        self.assertTrue(any("failure contradicted by ok" in p
                            for p in problems), problems)

    def test_bad_outcome_fails(self):
        provider = _provider(last_probe_outcome="bogus")
        problems = audit_catalog(_catalog_with_provider(provider))
        self.assertTrue(any("bad provider last_probe_outcome" in p
                            for p in problems))


class TestFoldIdentityEvidence(unittest.TestCase):
    """Identity canary chat calls are real probes (2026-12-21).

    TokenRouter's carried model (dead /models key, discovery empty so
    reverify never runs) published last_verified 8.9d old with no
    health stamp while identity attempts ran daily and their outcomes
    were discarded.
    """

    def _model(self):
        return {"id": "m", "last_verified": 10, "last_probe_at": None,
                "last_probe_outcome": None, "probe_ok": 0, "probe_total": 0}

    def test_conclusive_run_stamps_ok_and_counters(self):
        entry, model = {"models": [1]}, self._model()
        multi._fold_identity_evidence(
            entry, _Adapter(), model,
            {"attempts": 3, "ok": 3, "outcomes": ["ok"] * 3}, 1000)
        self.assertEqual(model["last_verified"], 1000)
        self.assertEqual(model["last_probe_at"], 1000)
        self.assertEqual(model["last_probe_outcome"], "ok")
        self.assertEqual((model["probe_ok"], model["probe_total"]), (3, 3))
        self.assertEqual(entry["last_probe_outcome"], "ok")
        self.assertEqual(entry["last_probe_ok_at"], 1000)

    def test_partial_ok_counts_attempts(self):
        entry, model = {"models": [1]}, self._model()
        multi._fold_identity_evidence(
            entry, _Adapter(), model,
            {"attempts": 3, "ok": 1,
             "outcomes": ["ok", "transient", "transient"]}, 1000)
        self.assertEqual(model["last_probe_outcome"], "ok")
        self.assertEqual((model["probe_ok"], model["probe_total"]), (1, 3))

    def test_all_auth_stamps_without_counters(self):
        entry, model = {"models": [1]}, self._model()
        multi._fold_identity_evidence(
            entry, _Adapter(), model,
            {"attempts": 3, "ok": 0, "outcomes": ["auth"] * 3}, 1000)
        self.assertEqual(model["last_probe_at"], 1000)
        self.assertEqual(model["last_probe_outcome"], "auth")
        self.assertEqual(model["last_verified"], 10)
        self.assertEqual((model["probe_ok"], model["probe_total"]), (0, 0))
        # No fresh ok evidence on the provider: failure stamps there too.
        self.assertEqual(entry["last_probe_outcome"], "auth")

    def test_all_transient_counts_and_stamps(self):
        entry, model = {"models": [1]}, self._model()
        multi._fold_identity_evidence(
            entry, _Adapter(), model,
            {"attempts": 3, "ok": 0, "outcomes": ["transient"] * 3}, 1000)
        self.assertEqual(model["last_probe_outcome"], "transient")
        self.assertEqual(model["probe_total"], 3)

    def test_mixed_failures_are_transient(self):
        entry, model = {"models": [1]}, self._model()
        multi._fold_identity_evidence(
            entry, _Adapter(), model,
            {"attempts": 2, "ok": 0, "outcomes": ["auth", "dead"]}, 1000)
        self.assertEqual(model["last_probe_outcome"], "transient")

    def test_no_attempts_no_stamp(self):
        entry, model = {"models": [1]}, self._model()
        multi._fold_identity_evidence(
            entry, _Adapter(), model,
            {"attempts": 0, "ok": 0, "outcomes": []}, 1000)
        self.assertIsNone(model["last_probe_at"])
        self.assertNotIn("last_probe_at", entry)

    def test_identity_phase2_reports_evidence(self):
        from src import verifier

        class Adapter:
            def chat_once(self, model_id, prompt, max_tokens=64):
                # Every rotating canary set's answers: the set is picked
                # by epoch week, so hardcoding one week's answers made
                # this test fail deterministically when the week rolled
                # (2026-12-24: set 2 -> set 0, CI red on main).
                return "ok", "42 mars 56 au 63 carbon", 10, "some/model"

        status, _notes, evidence = verifier.identity_phase2(
            Adapter(), "some/model", 0)
        self.assertEqual(status, "verified")
        self.assertEqual(evidence, {"attempts": 3, "ok": 3,
                                    "outcomes": ["ok"] * 3})

    def test_conclusive_identity_without_health_stamp_fails_audit(self):
        model = {"id": "m", "canonical_id": "m", "is_alias": False,
                 "canonical_siblings": [], "free": True, "price_micros": 0,
                 "context_length": 0, "supports_tools": None,
                 "supports_vision": None, "upstream_listed": None,
                 "identity": "suspect", "identity_checked_at": 5000,
                 "identity_attempted_at": 5000, "role_hint": "chat",
                 "last_probe_at": None, "last_probe_outcome": None}
        problems = audit_catalog(_catalog_with_provider(
            _provider(models=[model])))
        self.assertTrue(any("conclusive identity" in p for p in problems),
                        problems)
        model["last_probe_at"] = 5000
        model["last_probe_outcome"] = "ok"
        problems = audit_catalog(_catalog_with_provider(
            _provider(models=[model])))
        self.assertFalse(any("conclusive identity" in p for p in problems),
                         problems)


class TestDerivedProviderStamp(unittest.TestCase):
    """Derived stamp (OpenRouter rebuild) obeys is-it-answering too.

    Sweep 50817992912 failed its own audit: one OpenRouter model
    transient at T, siblings ok at T-1, derivation picked the latest
    stamp verbatim and published a provider failure contradicted by
    fresh ok evidence.
    """

    def _model(self, mid, at, outcome):
        return {"id": mid, "last_probe_at": at,
                "last_probe_outcome": outcome,
                "last_verified": at if outcome == "ok" else 90}

    def test_latest_transient_after_fresh_ok_derives_ok(self):
        provider = {"models": [self._model("a", 100, "ok"),
                               self._model("b", 101, "transient")]}
        stamp = _provider_health_stamp(provider)
        self.assertEqual(stamp, {"last_probe_at": 100,
                                 "last_probe_outcome": "ok",
                                 "last_probe_ok_at": 100})

    def test_failure_after_ok_aged_out_stays_failure(self):
        provider = {"models": [self._model("a", 100, "ok"),
                               self._model("b", 100 + 90000, "transient")]}
        stamp = _provider_health_stamp(provider)
        self.assertEqual(stamp["last_probe_outcome"], "transient")
        self.assertEqual(stamp["last_probe_ok_at"], 100)


if __name__ == "__main__":
    unittest.main()
