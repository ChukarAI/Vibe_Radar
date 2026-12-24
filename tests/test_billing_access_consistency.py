"""Billing/access_section consistency (live audit 2026-12-21).

Cline published access_section=credits_only (docs: free-model promos
are IDE/CLI only, explicitly not supported through the API; API use is
pay-as-you-go credits) while every model claimed billing
free_tier/no-card/no-deposit. Router and the portal's free-credits
filter read billing, so they saw the opposite of the section. The
spec now states free_credits, audit_catalog hard-rejects stated
billing/section contradictions (honest nulls pass), and every adapter
spec is swept so the next provider cannot reintroduce the split.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import publishers  # noqa: E402
from src.adapters.registry import build_adapters  # noqa: E402
from src.adapters.wave2 import ClineAdapter  # noqa: E402


def _model(mid="m", **over):
    m = {
        "id": mid, "canonical_id": mid, "is_alias": False,
        "canonical_siblings": [], "context_length": 0,
        "supports_tools": None, "supports_vision": None,
        "upstream_listed": None, "upstream_delisted_since": None, "role_hint": "chat",
        "identity": "unknown", "identity_checked_at": None,
        "identity_attempted_at": None, "identity_phase2_at": None,
        "identity_notes": None,
        "added_at": 1, "last_verified": None, "latency_ms": None,
        "latency_measured_at": None, "latency_samples": [],
        "probe_ok": 0, "probe_total": 0,
        "last_probe_at": None, "last_probe_outcome": None,
        "free": True, "price_micros": 0, "samples": 0,
        "latency_p50_ms": None, "success_rate": None,
        "billing": {"offer_type": "free_tier", "requires_card": False,
                    "requires_deposit": False},
        "tiers": [], "limits": {},
    }
    m.update(over)
    return m


def _catalog(section, model):
    return {
        "provider_models": [], "keyless_endpoints": [],
        "providers": [], "daily_free_chain": [], "infra_catalog": [],
        "providers_catalog": [{
            "provider_id": "p", "name": "P",
            "base_url": "https://example.com/v1",
            "access_section": section,
            "verification_status": "catalog_listed",
            "last_discovery_at": 1,
            "last_probe_at": None, "last_probe_outcome": None,
            "last_probe_ok_at": None,
            "models": [model],
        }],
    }


class TestBillingAccessAudit(unittest.TestCase):
    def test_cline_shape_rejected(self):
        # The exact live shape: credits_only + free_tier/no/no.
        out = _catalog("credits_only",
                       _model(free=False, price_micros=None))
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("credits_only" in p for p in problems),
                        problems)

    def test_credits_only_free_credits_passes(self):
        out = _catalog("credits_only", _model(
            free=False, price_micros=None,
            billing={"offer_type": "free_credits",
                     "requires_card": None, "requires_deposit": None}))
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_truly_free_card_or_trial_rejected(self):
        for billing in (
                {"offer_type": "free_tier", "requires_card": True,
                 "requires_deposit": False},
                {"offer_type": "trial", "requires_card": False,
                 "requires_deposit": False},
                {"offer_type": "free_credits", "requires_card": False,
                 "requires_deposit": False}):
            out = _catalog("truly_free", _model(billing=billing))
            problems = publishers.audit_catalog(out)
            self.assertTrue(any("truly_free" in p for p in problems),
                            (billing, problems))

    def test_card_or_deposit_no_no_rejected_unknown_passes(self):
        out = _catalog("card_or_deposit",
                       _model(free=False, price_micros=None))
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("card_or_deposit" in p for p in problems),
                        problems)
        # Honest nulls are a soft gap, not a contradiction.
        out = _catalog("card_or_deposit", _model(
            free=False, price_micros=None,
            billing={"offer_type": None, "requires_card": None,
                     "requires_deposit": None}))
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_free_flag_contradicting_section_rejected(self):
        out = _catalog("credits_only", _model(
            billing={"offer_type": "free_credits"}))
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("free=True contradicts" in p
                            for p in problems), problems)

    def test_bad_access_section_and_billing_types_rejected(self):
        out = _catalog("freeish", _model())
        self.assertTrue(any("bad access_section" in p
                            for p in publishers.audit_catalog(out)))
        out = _catalog("truly_free", _model(
            billing={"offer_type": "gratis", "requires_card": "no"}))
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("bad billing.offer_type" in p
                            for p in problems), problems)
        self.assertTrue(any("bad billing.requires_card" in p
                            for p in problems), problems)


class TestSpecBillingConsistency(unittest.TestCase):
    def test_cline_billing_is_credits(self):
        spec = ClineAdapter().spec
        self.assertEqual(spec.access_section, "credits_only")
        self.assertEqual(spec.default_billing.get("offer_type"),
                         "free_credits")
        self.assertIsNone(spec.default_billing.get("requires_card"))
        self.assertIsNone(spec.default_billing.get("requires_deposit"))

    def test_every_spec_billing_matches_its_section(self):
        for adapter in build_adapters():
            spec = adapter.spec
            billing = spec.default_billing or {}
            offer = billing.get("offer_type")
            with self.subTest(provider=spec.provider_id):
                if spec.access_section == "truly_free":
                    self.assertIn(offer, (None, "free_tier"))
                    self.assertIsNot(billing.get("requires_card"), True)
                    self.assertIsNot(
                        billing.get("requires_deposit"), True)
                elif spec.access_section == "credits_only":
                    self.assertEqual(offer, "free_credits")
                elif spec.access_section == "card_or_deposit":
                    self.assertTrue(
                        billing.get("requires_card") is True
                        or billing.get("requires_deposit") is True)
                else:
                    self.fail(
                        f"unknown access_section {spec.access_section!r}")


if __name__ == "__main__":
    unittest.main()
