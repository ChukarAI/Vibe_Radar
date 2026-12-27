"""README data-contract guard (2026-12-19).

The README's Data contracts section silently rotted: it still documented
only provider_models + keyless_endpoints long after providers_catalog,
infra_catalog, health stamps, identity, and benchmark fields shipped.
For the 1 Jan 2027 launch the public contract must name every top-level
catalog section and the load-bearing model fields; this test fails when
a new section ships without being documented.
"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Fields a consumer (Vibe Router) depends on; each must stay documented.
MODEL_FIELDS = [
    "canonical_id", "is_alias", "canonical_siblings", "identity",
    "identity_phase2_at", "upstream_listed",
    "context_length", "supports_tools", "supports_vision",
    "free", "price_micros", "billing", "limits", "limit_basis",
    "limit_source", "limit_note", "reset_window",
    "grant_tokens_total", "tiers",
    "last_verified", "last_probe_at", "last_probe_outcome",
    "probe_ok", "probe_total", "success_rate",
    "latency_p50_ms", "tier", "quality_score", "quality_source",
    "coding_rating", "coding_source", "webdev_rating", "webdev_source",
]

INFRA_FIELDS = [
    "wake_mechanism", "quota_kind", "max_session_minutes",
    "sanctions_clause",
]

PROVIDER_FIELDS = [
    "provider_id", "wire_format", "trust_tier", "access_section",
    "verification_status", "live_probed", "catalog_listed",
    "last_discovery_at",
    "last_probe_at", "last_probe_outcome", "last_probe_ok_at",
    "account_gated", "not_free",
]


class TestReadmeContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readme = (ROOT / "README.md").read_text(encoding="utf-8")
        cls.catalog = json.loads(
            (ROOT / "docs" / "catalog.json").read_text(encoding="utf-8"))

    def test_every_top_level_section_documented(self):
        for key in self.catalog:
            self.assertIn(f"`{key}", self.readme,
                          f"catalog section {key!r} not documented in README")

    def test_model_fields_documented(self):
        for field in MODEL_FIELDS:
            self.assertIn(f"`{field}`", self.readme,
                          f"model field {field!r} not documented in README")

    def test_provider_fields_documented(self):
        for field in PROVIDER_FIELDS:
            self.assertIn(f"`{field}`", self.readme,
                          f"provider field {field!r} not documented in README")

    def test_infra_fields_documented_and_present(self):
        infra_keys = set()
        for entry in self.catalog["infra_catalog"]:
            infra_keys |= set(entry)
        for field in INFRA_FIELDS:
            self.assertIn(f"`{field}`", self.readme,
                          f"infra field {field!r} not documented in README")
            self.assertIn(field, infra_keys,
                          f"infra field {field!r} absent from catalog")

    def test_documented_fields_exist_in_live_catalog(self):
        # Reverse guard: do not document fields the catalog no longer emits.
        model_keys = set()
        for provider in self.catalog["providers_catalog"]:
            for model in provider["models"]:
                model_keys |= set(model)
        limit_keys = set()
        for provider in self.catalog["providers_catalog"]:
            for model in provider["models"]:
                limit_keys |= set(model.get("limits") or {})
        for field in MODEL_FIELDS:
            self.assertIn(field, model_keys | limit_keys,
                          f"documented field {field!r} absent from catalog")


if __name__ == "__main__":
    unittest.main()
