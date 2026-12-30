"""Sweep failure alert must close on recovery (30 Dec 2026).

Live audit: issue #1 "Radar sweep failing" was opened 2026-12-21 and
stayed open through nine days of successful sweeps (latest scheduled
sweep 52758789493 success 2026-12-30T13:21Z) because the workflow
only ever opened/commented the alert on failure and never closed it
on success. A stale open alert publishes a false "sweep failing"
claim at launch and buries the next real failure as a comment on an
ancient thread.

The workflow YAML has no test runner, so these guards read
.github/workflows/radar.yml source the way test_readme_contract
reads the README.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = (ROOT / ".github" / "workflows" / "radar.yml").read_text()


def step_block(name):
    """Return the YAML text of one named step (up to the next step)."""
    start = WORKFLOW.index(f"- name: {name}")
    nxt = WORKFLOW.find("\n      - name: ", start + 1)
    return WORKFLOW[start:] if nxt == -1 else WORKFLOW[start:nxt]


class SweepAlertRecovery(unittest.TestCase):
    def test_failure_step_alerts_only_on_failure(self):
        block = step_block("Alert on sweep failure")
        self.assertIn("if: failure()", block)
        self.assertIn('title="Radar sweep failing"', block)
        self.assertIn("gh issue create", block)
        self.assertIn("gh issue comment", block)

    def test_success_step_closes_the_alert(self):
        block = step_block("Close sweep failure alert on recovery")
        self.assertIn("if: success()", block)
        self.assertIn('title="Radar sweep failing"', block)
        self.assertIn("gh issue close", block)

    def test_alert_lookup_matches_exact_title(self):
        # A substring title search must never comment on or close an
        # unrelated issue that merely mentions the phrase.
        for name in ("Alert on sweep failure",
                     "Close sweep failure alert on recovery"):
            block = step_block(name)
            self.assertIn('select(.title == "Radar sweep failing")', block)

    def test_recovery_step_runs_after_the_sweep(self):
        # Closing must come after the pipeline + commit steps, so a
        # run that fails late still leaves the alert open.
        self.assertLess(WORKFLOW.index("- name: Run radar pipeline"),
                        WORKFLOW.index("- name: Close sweep failure alert"))
        self.assertLess(WORKFLOW.index("- name: Commit and push radar state"),
                        WORKFLOW.index("- name: Close sweep failure alert"))

    def test_both_steps_use_the_same_title(self):
        titles = re.findall(r'title="([^"]+)"', WORKFLOW)
        self.assertEqual(titles, ["Radar sweep failing"] * 2)


if __name__ == "__main__":
    unittest.main()
