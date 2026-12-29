"""Free-infra catalog v1 (2026-12-18 research snapshot)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.infra import infra_catalog


class InfraCatalog(unittest.TestCase):
    def test_ranked_and_flagged(self):
        entries = infra_catalog()
        self.assertGreaterEqual(len(entries), 15)
        self.assertEqual(entries[0]["id"], "railway")
        ranks = [e["rank"] for e in entries]
        self.assertEqual(ranks, sorted(ranks))
        for e in entries:
            self.assertEqual(e["verification"], "researched_unverified")
            self.assertEqual(e["checked_at"], "2026-12-18")
            self.assertIn(e["viable"], (True, None))
            if e["viable"] is True:
                # Viable = usable with no card and no KYC: both must
                # be stated False, unknown is conditional.
                self.assertIs(e["card"], False, e["id"])
                self.assertIs(e["kyc"], False, e["id"])

    def test_known_bars_absent(self):
        ids = {e["id"] for e in infra_catalog()}
        for barred in ("supabase", "daytona", "oracle", "modal", "hf-spaces"):
            self.assertNotIn(barred, ids)

    def test_runtime_shape_for_agent_button(self):
        # One on/off button, different adapters: every entry states how
        # it wakes (or honestly null), whether quota resets or is a
        # one-time fuel tank, and never claims sanctions clearance.
        by_id = {e["id"]: e for e in infra_catalog()}
        for e in by_id.values():
            self.assertIn(e["wake_mechanism"],
                          ("http_wake", "api_resume", "polling",
                           "always_on", "alarm", None), e["id"])
            self.assertIn(e["quota_kind"],
                          ("recurring", "one_time", None), e["id"])
            self.assertIn(e["sanctions_clause"], (True, None), e["id"])
        self.assertEqual(by_id["railway"]["wake_mechanism"], "polling")
        self.assertEqual(by_id["freestyle"]["wake_mechanism"], "api_resume")
        self.assertEqual(by_id["render"]["wake_mechanism"], "http_wake")
        self.assertEqual(by_id["netlify-server"]["wake_mechanism"],
                         "http_wake")
        self.assertEqual(by_id["e2b"]["quota_kind"], "one_time")
        self.assertEqual(by_id["e2b"]["max_session_minutes"], 60)
        self.assertEqual(by_id["github-codespaces"]["max_session_minutes"],
                         720)
        self.assertIs(by_id["render"]["sanctions_clause"], True)
        # Data/queue entries have no host to wake: honest null.
        self.assertIsNone(by_id["neon"]["wake_mechanism"])

    def test_audit_rejects_bad_infra(self):
        from src.publishers import audit_catalog
        good = {"provider_models": [], "keyless_endpoints": [],
                "providers_catalog": [], "daily_free_chain": [],
                "infra_catalog": infra_catalog()}
        self.assertEqual(audit_catalog(good), [])
        bad = {**good, "infra_catalog": [dict(e) for e in infra_catalog()]}
        bad["infra_catalog"][0]["wake_mechanism"] = "browser_only"
        bad["infra_catalog"][1]["sanctions_clause"] = False
        bad["infra_catalog"][2]["rank"] = bad["infra_catalog"][0]["rank"]
        # Viable with an unstated card rule is the CodeSandbox shape:
        # unknown must publish conditional, never viable.
        codesandbox = next(e for e in bad["infra_catalog"]
                           if e["id"] == "codesandbox")
        codesandbox["viable"] = True
        problems = audit_catalog(bad)
        self.assertTrue(any("wake_mechanism" in p for p in problems))
        self.assertTrue(any("sanctions_clause" in p for p in problems))
        self.assertTrue(any("rank" in p for p in problems))
        self.assertTrue(any("viable but card/kyc not stated false" in p
                            for p in problems))


if __name__ == "__main__":
    unittest.main()
