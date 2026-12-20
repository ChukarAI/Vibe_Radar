import unittest
from src.model_identity import canonical_model_id


class CanonicalFoldTest(unittest.TestCase):
    def test_colon_size_tag_folds(self):
        self.assertEqual(canonical_model_id("gpt-oss:20b"), "gpt-oss-20b")
        self.assertEqual(canonical_model_id("openai/gpt-oss-20b"),
                         canonical_model_id("gpt-oss:20b"))

    def test_generic_alias_never_folds(self):
        self.assertNotEqual(canonical_model_id("bazaarlink/auto:free"),
                            canonical_model_id("kilo/auto:free"))
        self.assertEqual(canonical_model_id("auto:free"), "auto-free")

    def test_version_dot_folds_to_dash(self):
        # Kenari spells versions with dashes; everyone else with dots.
        # Before the fold these were two canonical groups for one model.
        self.assertEqual(canonical_model_id("glm-4-7-flash:free"),
                         canonical_model_id("@cf/zai-org/glm-4.7-flash"))
        self.assertEqual(canonical_model_id("laguna-xs-2-1:free"),
                         canonical_model_id("poolside/laguna-xs-2.1"))
        self.assertEqual(canonical_model_id("glm-4.7-flash"), "glm-4-7-flash")

    def test_audit_rejects_stale_canonical_spelling(self):
        from src.publishers import audit_catalog
        out = {"provider_models": [{
            "id": "z-ai/glm-4.7-flash:free", "canonical_id": "glm-4.7-flash",
            "free": True, "price_micros": 0, "context_length": 1}],
            "keyless_endpoints": [], "providers_catalog": [],
            "daily_free_chain": []}
        self.assertTrue(any("canonical_id" in p
                            for p in audit_catalog(out)))

    def test_flash_families_stay_distinct(self):
        self.assertNotEqual(canonical_model_id("google/gemini-3.5-flash"),
                            canonical_model_id("deepseek/deepseek-v4.1-flash"))


if __name__ == "__main__":
    unittest.main()


class HealthStampTest(unittest.TestCase):
    def test_explicit_stamp_wins(self):
        from src.publishers import _health_stamp
        m = {"last_probe_at": 100, "last_probe_outcome": "transient",
             "probe_ok": 3, "probe_total": 3, "last_verified": 50}
        self.assertEqual(_health_stamp(m),
                         {"last_probe_at": 100,
                          "last_probe_outcome": "transient"})

    def test_backfill_only_when_every_probe_ok(self):
        from src.publishers import _health_stamp
        m = {"probe_ok": 2, "probe_total": 2, "last_verified": 50}
        self.assertEqual(_health_stamp(m),
                         {"last_probe_at": 50, "last_probe_outcome": "ok"})
        mixed = {"probe_ok": 1, "probe_total": 2, "last_verified": 50}
        self.assertEqual(_health_stamp(mixed),
                         {"last_probe_at": None, "last_probe_outcome": None})
        unprobed = {"probe_ok": 0, "probe_total": 0, "last_verified": 50}
        self.assertIsNone(_health_stamp(unprobed)["last_probe_at"])

    def test_audit_rejects_unpaired_stamp(self):
        from src.publishers import audit_catalog
        out = {"provider_models": [{
            "id": "a/b:free", "canonical_id": "b", "free": True,
            "price_micros": 0, "context_length": 1,
            "last_probe_at": 100, "last_probe_outcome": None}],
            "keyless_endpoints": [], "providers_catalog": [],
            "daily_free_chain": ["openrouter/a/b:free"]}
        self.assertTrue(any("unpaired health stamp" in p
                            for p in audit_catalog(out)))

    def test_carry_stated_backfills_stamp(self):
        from src import multi
        fresh = {"context_length": 0, "supports_tools": None,
                 "supports_vision": None, "upstream_listed": None,
                 "last_probe_at": None, "last_probe_outcome": None,
                 "latency_ms": None, "latency_measured_at": None,
                 "latency_samples": [], "probe_ok": 0, "probe_total": 0}
        old = {"probe_ok": 2, "probe_total": 2, "last_verified": 50}
        multi._carry_stated(fresh, old)
        self.assertEqual(fresh["last_probe_at"], 50)
        self.assertEqual(fresh["last_probe_outcome"], "ok")

    def test_openrouter_entry_carries_probe_evidence(self):
        from src import multi
        catalog = {"provider_models": [{
            "id": "a/b:free", "context_length": 10, "supports_tools": True,
            "last_verified": 50, "probe_ok": 2, "probe_total": 2,
            "latency_ms": 123, "latency_samples": [123]}]}
        entry = multi._openrouter_entry(catalog, 99)
        model = entry["models"][0]
        self.assertEqual(model["probe_total"], 2)
        self.assertEqual(model["latency_ms"], 123)
