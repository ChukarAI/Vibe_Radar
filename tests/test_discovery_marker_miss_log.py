"""Discovery marker-miss diagnostics (2026-12-27).

Live audit: Empero went 3 -> 0 published models. Its public /models
genuinely lists no free chat row any more (5 rows read live
2026-12-27: 4 priced chat, 1 free speech), so 0 was correct — but
the sweep log said only "0 free models discovered (dropped 0
non-chat)" with no row count and no payload shape, which cannot
distinguish marker drift from an empty free list or a failed fetch.
discover() now logs the total row count and, when the marker matched
nothing, the shape of all rows (discover_fixed already fell back to
all rows). TokenRouter's custom discover gets the same treatment.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.adapters.wave1 import TokenRouterAdapter  # noqa: E402
from src.adapters.wave4 import EmperoAdapter  # noqa: E402

# Exact live Empero row shapes, 2026-12-27 (prices trimmed).
PRICED_CHAT = {"id": "empero/kojo", "kind": "chat",
               "pricing_per_million": {"prompt": "0.2",
                                       "completion": "1.25"}}
FREE_SPEECH = {"id": "empero/pivo-v1", "kind": "speech",
               "pricing_per_million": {"prompt": "0", "completion": "0"}}
FREE_CHAT = {"id": "empero/free-chat", "kind": "chat",
             "pricing_per_million": {"prompt": "0", "completion": "0"}}


class TestMarkerMissLog(unittest.TestCase):
    def test_empero_zero_free_logs_rows_and_shape(self):
        adapter = EmperoAdapter()
        rows = [PRICED_CHAT, FREE_SPEECH]
        with mock.patch.object(adapter, "fetch_models_payload",
                               return_value=rows):
            with self.assertLogs("src.adapters.openai_compat",
                                 level="INFO") as logs:
                out = adapter.discover()
        self.assertEqual(out, [])
        text = "\n".join(logs.output)
        self.assertIn("empero: 0 free models discovered of 2 rows", text)
        self.assertIn("empero: payload shape", text)
        self.assertIn("pricing_per_million", text)

    def test_marker_hit_logs_row_count(self):
        adapter = EmperoAdapter()
        rows = [PRICED_CHAT, FREE_CHAT]
        with mock.patch.object(adapter, "fetch_models_payload",
                               return_value=rows):
            with self.assertLogs("src.adapters.openai_compat",
                                 level="INFO") as logs:
                out = adapter.discover()
        self.assertEqual([m["id"] for m in out], ["empero/free-chat"])
        self.assertIn("empero: 1 free models discovered of 2 rows",
                      "\n".join(logs.output))

    def test_tokenrouter_zero_free_logs_rows_and_shape(self):
        adapter = TokenRouterAdapter()
        rows = [{"id": "openai/gpt-5.6", "object": "model"}]
        with mock.patch.object(adapter, "get_json",
                               return_value=(200, [])) as _pricing, \
                mock.patch.object(adapter, "fetch_models_payload",
                                  return_value=rows):
            # Row-count line logs via wave1, shape via openai_compat.
            with self.assertLogs(level="INFO") as logs:
                out = adapter.discover()
        self.assertEqual(out, [])
        text = "\n".join(logs.output)
        self.assertIn("tokenrouter: 0 free models discovered of 1 rows",
                      text)
        self.assertIn("tokenrouter: payload shape", text)


if __name__ == "__main__":
    unittest.main()
