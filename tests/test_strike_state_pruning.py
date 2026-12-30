"""Strike-state pruning must not wipe tracked counters.

Live audit 2026-12-30: main pruned state["strikes"] to
provider_models ids + keyless:<endpoint> keys every sweep. A
baseline-pending model is not in provider_models until it verifies,
so scaledown/toolcall:free (transient HTTP 400 on every probe)
struck 1, was pruned, and struck 1 again forever: baseline_pending
never drained, baseline_complete stayed False for weeks, and the
published strikes dict was always {}. The same prune wiped
keyless:<endpoint>:<model> counters, making the keyless per-model
removal after MAX_STRIKES unreachable (one probe per model per
sweep can never reach 3 inside a single sweep).
"""
import unittest

from src import main as radar_main


def _state(pending=()):
    return {
        "posts": {}, "entities": {}, "strikes": {}, "strike_at": {},
        "baseline_complete": False,
        "baseline_pending": sorted(pending),
        "baseline_snapshot_taken": True, "baseline_announced": False,
        "keyless_seeded": [],
    }


def _catalog():
    return {
        "provider_models": [{"id": "a/b:free"}],
        "keyless_endpoints": [
            {"name": "Pollinations Text", "models": ["openai-fast"]},
            {"name": "Kilo Gateway",
             "models": [{"id": "kilo-auto/free"}]},
        ],
    }


class TestPruneStrikeState(unittest.TestCase):
    def test_baseline_transient_drains_after_three_sweeps(self):
        # The exact live loop: apply outcomes, then prune, per sweep.
        state = _state(["scaledown/toolcall:free"])
        retryable = [{"openrouter_id": "scaledown/toolcall:free",
                      "_probe_outcome": "transient"}]
        for expected in (1, 2):
            radar_main._apply_baseline_outcomes(state, [], retryable)
            radar_main._prune_strike_state(state, _catalog())
            self.assertEqual(state["baseline_pending"],
                             ["scaledown/toolcall:free"])
            self.assertEqual(state["strikes"],
                             {"scaledown/toolcall:free": expected})
            self.assertFalse(state["baseline_complete"])
        radar_main._apply_baseline_outcomes(state, [], retryable)
        radar_main._prune_strike_state(state, _catalog())
        self.assertEqual(state["baseline_pending"], [])
        self.assertEqual(state["strikes"], {})
        self.assertTrue(state["baseline_complete"])

    def test_keyless_model_and_endpoint_strikes_survive(self):
        state = _state()
        state["strikes"] = {
            "keyless:Pollinations Text": 1,
            "keyless:Pollinations Text:openai-fast": 2,
            "keyless:Kilo Gateway:kilo-auto/free": 1,
        }
        radar_main._prune_strike_state(state, _catalog())
        self.assertEqual(state["strikes"], {
            "keyless:Pollinations Text": 1,
            "keyless:Pollinations Text:openai-fast": 2,
            "keyless:Kilo Gateway:kilo-auto/free": 1,
        })

    def test_untracked_counters_still_pruned(self):
        state = _state(["pending/model:free"])
        state["strikes"] = {
            "a/b:free": 1,                       # provider_models
            "pending/model:free": 2,             # baseline pending
            "gone/model:free": 2,                # expired/untracked
            "keyless:Pollinations Text:gone": 1,  # model left endpoint
            "keyless:Removed Endpoint": 1,       # endpoint gone
        }
        state["strike_at"] = {
            "a/b:free": 100, "gone/model:free": 100,
            "pending/model:free": 100,
        }
        radar_main._prune_strike_state(state, _catalog())
        self.assertEqual(state["strikes"],
                         {"a/b:free": 1, "pending/model:free": 2})
        self.assertEqual(state["strike_at"],
                         {"a/b:free": 100, "pending/model:free": 100})


if __name__ == "__main__":
    unittest.main()
