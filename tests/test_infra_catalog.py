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
                self.assertIsNot(e["card"], True, e["id"])
                self.assertIsNot(e["kyc"], True, e["id"])

    def test_known_bars_absent(self):
        ids = {e["id"] for e in infra_catalog()}
        for barred in ("supabase", "daytona", "oracle", "modal", "hf-spaces"):
            self.assertNotIn(barred, ids)


if __name__ == "__main__":
    unittest.main()
