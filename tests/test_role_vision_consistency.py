"""Role/vision consistency (live audit 2026-12-22).

Requesty stated supports_vision=False per-model for
nvidia/nemotron-3-nano-omni-30b-a3b-reasoning (its gemma sibling
states True, so the False is a real per-route statement, not a
default), yet role_hint published "vision" from the "omni" name
marker. A Router picking a vision route by role_hint would send
images to a route the provider says takes none. Stated
supports_vision=False now beats the name-derived role at stamp time
(multi), at publish repair for persisted entries (publishers), and
audit_catalog hard-rejects the contradicted shape. Vision-True and
vision-unstated name-derived roles are unchanged.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import publishers  # noqa: E402
from src.adapters.base import role_hint  # noqa: E402

OMNI = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"


def _model(mid=OMNI, **over):
    m = {
        "id": mid, "canonical_id": "nemotron-3-nano-omni-30b-a3b-reasoning",
        "is_alias": False, "canonical_siblings": [],
        "context_length": 131072, "supports_tools": False,
        "supports_vision": False, "upstream_listed": None, "upstream_delisted_since": None,
        "role_hint": "vision", "identity": "verified",
        "identity_checked_at": 1, "identity_attempted_at": 1,
        "identity_phase2_at": None,
        "identity_notes": None, "added_at": 1, "last_verified": 1,
        "latency_ms": 100, "latency_measured_at": 1,
        "latency_samples": [100], "probe_ok": 1, "probe_total": 1,
        "last_probe_at": 1, "last_probe_outcome": "ok",
        "free": True, "price_micros": 0, "samples": 1,
        "latency_p50_ms": 100, "success_rate": 1.0,
        "billing": {"offer_type": "free_tier", "requires_card": False,
                    "requires_deposit": False},
        "tiers": [], "limits": {},
    }
    m.update(over)
    return m


def _catalog(model):
    return {
        "provider_models": [], "keyless_endpoints": [],
        "providers": [], "daily_free_chain": [], "infra_catalog": [],
        "providers_catalog": [{
            "provider_id": "requesty", "name": "Requesty",
            "base_url": "https://router.requesty.ai/v1",
            "access_section": "truly_free",
            "verification_status": "live_probed",
            "last_discovery_at": 1, "last_probe_at": 1,
            "last_probe_outcome": "ok", "last_probe_ok_at": 1,
            "models": [model],
        }],
    }


class DeriveTest(unittest.TestCase):
    def test_stated_false_beats_name(self):
        self.assertEqual(role_hint(OMNI, False), "chat")

    def test_stated_true_and_unstated_keep_vision(self):
        self.assertEqual(role_hint(OMNI, True), "vision")
        self.assertEqual(role_hint(OMNI, None), "vision")
        self.assertEqual(role_hint(OMNI), "vision")

    def test_code_role_unaffected(self):
        self.assertEqual(role_hint("qwen2.5-coder-32b", False), "code")


class PublishRepairTest(unittest.TestCase):
    def test_persisted_vision_role_repaired(self):
        self.assertEqual(publishers._role_hint(_model()), "chat")

    def test_fallback_role_repaired_by_entry_vision(self):
        entry = {"id": OMNI, "supports_vision": False}
        fallback = {"id": OMNI, "role_hint": "vision",
                    "supports_vision": True}
        self.assertEqual(publishers._role_hint(entry, fallback), "chat")

    def test_vision_true_keeps_role(self):
        self.assertEqual(
            publishers._role_hint(_model(supports_vision=True)), "vision")

    def test_remote_model_repaired(self):
        remote = publishers._remote_model(OMNI, 131072, False,
                                          "vision", False)
        self.assertEqual(remote["role_hint"], "chat")


class AuditTest(unittest.TestCase):
    def test_contradiction_rejected(self):
        problems = publishers.audit_catalog(_catalog(_model()))
        self.assertTrue(any("role_hint vision contradicts" in p
                            for p in problems), problems)

    def test_repaired_shape_passes(self):
        problems = publishers.audit_catalog(
            _catalog(_model(role_hint="chat")))
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
