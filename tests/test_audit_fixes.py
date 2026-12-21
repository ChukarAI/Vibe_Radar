"""Regression tests for the 2026-12-16 audit fixes (5 approved fixes)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, extractor, multi, publishers, sources  # noqa: E402
from src import main as radar_main  # noqa: E402
from src.adapters.base import ProviderSpec  # noqa: E402
from unittest import mock  # noqa: E402
import time  # noqa: E402

TG_HREF_FIXTURE = """
<div class="tgme_widget_message js-widget_message" data-post="bynara_ai/42">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_text js-message_text" dir="auto">Free models are back! <a href="https://bynara.id/pricing" target="_blank">claim here</a> or see <a href="https://t.me/bynara_ai/40">previous post</a> and <a href="https://bynara.id/pricing">again</a></div>
    <div class="tgme_widget_message_footer"><time datetime="2026-12-16T10:00:00+00:00">Dec 16</time></div>
  </div>
</div>
"""


class TestTelegramHrefs(unittest.TestCase):
    def test_href_urls_appended_to_text(self):
        items = sources._parse_telegram_page(TG_HREF_FIXTURE, "bynara_ai")
        self.assertEqual(len(items), 1)
        # Provider URL survives exactly once; t.me self-link excluded.
        self.assertEqual(items[0]["text"].count("https://bynara.id/pricing"), 1)
        self.assertNotIn("https://t.me/bynara_ai/40", items[0]["text"])


class TestAllowlistProviderDomains(unittest.TestCase):
    def test_own_provider_domains_allowed(self):
        for url in (
            "https://bynara.id/pricing",
            "https://router.bynara.id/v1",
            "https://runcomputer.id",
            "https://tokenharbor.ai",
            "https://requesty.ai",
            "https://kilo.ai",
            "https://llm7.io",
            "https://z.ai",
            "https://api.siliconflow.com/v1",
            "https://bazaarlink.ai",
            "https://cline.bot",
            "https://api.airforce",
            "https://agnes-ai.com",
            "https://api.atria-asi.ai/docs",
            "https://b.ai",
            "https://tokenrouter.com",
            "https://aihubmix.com",
            "https://orcarouter.ai",
            "https://tokenra.io",
            "https://inference.dahl.global",
            "https://build.nvidia.com",
            "https://ollama.com",
        ):
            self.assertTrue(extractor.domain_allowed(url), url)

    def test_unrelated_domain_still_dropped(self):
        self.assertFalse(extractor.domain_allowed("https://evil.example.com/free"))
        self.assertFalse(extractor.domain_allowed("https://notbynara.id.evil.com/"))


class TestDedupBeforeCap(unittest.TestCase):
    def _posts(self, source, n, start=0):
        return [{"id": f"{source}:{i}", "source": source, "title": "t",
                 "url": "https://example.com", "text": "x", "ts": 1000 + i}
                for i in range(start, start + n)]

    def test_seen_posts_do_not_consume_cap_slots(self):
        # 40 seen telegram posts + 5 unseen HN posts: without dedup-before-
        # cap the round-robin window is mostly seen posts.
        tg = self._posts("telegram:x", 40)
        hn = self._posts("hn", 5)
        seen = {p["id"] for p in tg}
        with mock.patch.object(sources, "fetch_hn_posts", return_value=hn), \
                mock.patch.object(sources, "fetch_rss_posts", return_value=[]), \
                mock.patch.object(sources, "fetch_reddit_posts", return_value=[]), \
                mock.patch.object(sources, "fetch_x_list_posts", return_value=[]), \
                mock.patch.object(sources, "fetch_telegram_posts", return_value=tg):
            merged = sources.collect_posts(seen_ids=seen)
        self.assertEqual({p["id"] for p in merged}, {p["id"] for p in hn})

    def test_windows_widened(self):
        self.assertEqual(config.HN_LOOKBACK_HOURS, 48)


class _KeyedStub:
    """Keyed adapter stub: gated/* probes auth, the rest ok."""
    keys = ["test-key"]

    def __init__(self, spec):
        self.spec = spec
        self.probe_calls = []

    def probe(self, model_id):
        self.probe_calls.append(model_id)
        outcome = "auth" if model_id.startswith("gated/") else "ok"
        return {"outcome": outcome, "supports_tools": None,
                "measured_limits": {}, "quota": False, "latency_ms": 5,
                "echoed_model": model_id if outcome == "ok" else None,
                "prompt_tokens": 2 if outcome == "ok" else None}

    def chat_once(self, model_id, prompt, max_tokens=64):
        return "transient", "", None, None


class TestAuthHoldEscape(unittest.TestCase):
    def test_gated_model_stops_holding_provider_after_limit(self):
        spec = ProviderSpec(provider_id="keyed", name="Keyed",
                            base_url="https://example.invalid/v1",
                            claim_url="https://example.invalid",
                            requires_key=True)
        adapter = _KeyedStub(spec)
        entry = {"provider_id": "keyed", "models": []}
        pstate = {"pending": [], "strikes": {}, "snapshot_taken": False,
                  "baseline_done": False, "last_canary_at": 0}
        discovered = [
            {"id": "gated/model", "context_length": 0, "supports_tools": None},
            {"id": "open/model", "context_length": 0, "supports_tools": None},
        ]
        now = int(time.time())
        # Sweeps 1-2: auth holds the provider; open/model never probed.
        for i in range(2):
            multi._run_live(adapter, entry, pstate, discovered,
                            now + i * 3600, None, {"remaining": 0})
            self.assertEqual(entry["models"], [])
            self.assertNotIn("open/model", adapter.probe_calls)
        self.assertEqual(pstate["auth_holds"], {"gated/model": 2})
        # Sweep 3: limit reached -> per-model dead, drain continues past it.
        multi._run_live(adapter, entry, pstate, discovered,
                        now + 2 * 3600, None, {"remaining": 0})
        self.assertEqual([m["id"] for m in entry["models"]], ["open/model"])
        self.assertIn("gated/model", pstate["dead"])
        self.assertEqual(pstate["auth_holds"], {})

    def test_pstate_normalizes_auth_holds(self):
        state = {"providers_state": {"x": {"auth_holds": {"a": 2, "b": "no"}}}}
        pstate = multi._pstate(state, "x")
        self.assertEqual(pstate["auth_holds"], {"a": 2})
        state2 = {}
        self.assertEqual(multi._pstate(state2, "y")["auth_holds"], {})


class TestCheckpointAndGeminiTimeout(unittest.TestCase):
    def test_state_saved_despite_publisher_crash(self):
        state = {"baseline_complete": True, "baseline_snapshot_taken": True,
                 "baseline_pending": [], "baseline_announced": True,
                 "posts": {}, "strikes": {}, "keyless_seeded": [],
                 "entities": {}}
        catalog = {"provider_models": [], "keyless_endpoints": [],
                   "providers_catalog": []}
        saves = []
        with mock.patch.object(radar_main, "load_state", return_value=state), \
                mock.patch.object(radar_main, "_load_catalog", return_value=catalog), \
                mock.patch.object(radar_main, "load_affiliates", return_value={}), \
                mock.patch.object(radar_main, "fetch_openrouter_free_models",
                                  return_value=[]), \
                mock.patch.object(radar_main, "collect_posts", return_value=[]), \
                mock.patch.object(radar_main, "prefilter", return_value=[]), \
                mock.patch.object(radar_main, "extract_deals",
                                  return_value=([], [])), \
                mock.patch.object(radar_main, "verify_new_deals",
                                  return_value=([], [])), \
                mock.patch.object(radar_main, "reverify_catalog",
                                  return_value=(catalog, [])), \
                mock.patch.object(radar_main, "run_adapters", return_value={}), \
                mock.patch.object(radar_main, "write_catalog",
                                  side_effect=RuntimeError("boom")), \
                mock.patch.object(radar_main, "save_state",
                                  side_effect=lambda s: saves.append(True)):
            with self.assertRaises(RuntimeError):
                radar_main.main()
        # Checkpoint after adapters + finally around publishers.
        self.assertGreaterEqual(len(saves), 2)

    def test_gemini_client_has_60s_timeout(self):
        import types as _types
        fake_genai = _types.ModuleType("google.genai")
        fake_types = _types.ModuleType("google.genai.types")
        captured = {}

        class FakeHttpOptions:
            def __init__(self, timeout=None):
                captured["timeout"] = timeout

        class FakeClient:
            def __init__(self, api_key=None, http_options=None):
                captured["http_options"] = http_options
                raise RuntimeError("stop here")

        fake_genai.Client = FakeClient
        fake_genai.types = fake_types
        fake_types.HttpOptions = FakeHttpOptions
        fake_google = _types.ModuleType("google")
        fake_google.genai = fake_genai
        with mock.patch.dict(sys.modules, {"google": fake_google,
                                           "google.genai": fake_genai,
                                           "google.genai.types": fake_types}):
            # Client construction raising is outside the per-model try, so
            # it propagates; we only assert the timeout was passed.
            with self.assertRaises(RuntimeError):
                extractor._gemini_extract("prompt", ["k"])
        self.assertEqual(captured["timeout"], 60_000)


class TestProviderFreshness(unittest.TestCase):
    NOW = 1_800_000_000

    def _entry(self, **kw):
        entry = {"provider_id": "x", "verification_status": "live_probed",
                 "models": [{"id": "m"}]}
        entry.update(kw)
        return entry

    def test_migration_initializes_without_staling(self):
        entry = self._entry()  # no last_discovery_at (pre-fix catalog)
        multi._apply_freshness(entry, False, self.NOW)
        self.assertEqual(entry["last_discovery_at"], self.NOW)
        self.assertEqual(len(entry["models"]), 1)

    def test_successful_discovery_stamps(self):
        entry = self._entry(last_discovery_at=self.NOW - 30 * 86400)
        multi._apply_freshness(entry, True, self.NOW)
        self.assertEqual(entry["last_discovery_at"], self.NOW)
        self.assertEqual(len(entry["models"]), 1)

    def test_stale_after_7_days_clears_models(self):
        entry = self._entry(last_discovery_at=self.NOW - 8 * 86400)
        multi._apply_freshness(entry, False, self.NOW)
        self.assertEqual(entry["models"], [])
        self.assertEqual(entry["verification_status"], "stale")

    def test_within_7_days_keeps_models(self):
        entry = self._entry(last_discovery_at=self.NOW - 6 * 86400)
        multi._apply_freshness(entry, False, self.NOW)
        self.assertEqual(len(entry["models"]), 1)
        self.assertEqual(entry["verification_status"], "live_probed")

    def test_keyless_endpoint_cleared_when_entry_empties(self):
        spec = ProviderSpec(provider_id="llm7", name="LLM7",
                            base_url="https://example.invalid/v1",
                            claim_url="https://example.invalid",
                            requires_key=False, keyless_name="LLM7",
                            keyless_base_url="https://example.invalid/v1",
                            keyless_check_url="https://example.invalid/v1/models")
        catalog = {"keyless_endpoints": [
            {"name": "LLM7", "models": ["a", "b"], "last_verified": 1}]}
        multi._emit_keyless_endpoint(catalog, spec, {"models": []}, self.NOW)
        self.assertEqual(catalog["keyless_endpoints"][0]["models"], [])

    def test_router_feed_excludes_stale(self):
        catalog = {"providers_catalog": [{
            "provider_id": "dead", "name": "Dead", "access_section": "truly_free",
            "verification_status": "stale", "base_url": "https://example.invalid",
            "claim_url": "https://example.invalid", "models": [{"id": "m"}],
        }], "provider_models": [], "keyless_endpoints": []}
        feed = publishers.build_router_feed(catalog, {})
        self.assertEqual(feed["sections"]["free"], [])
        self.assertEqual(feed["sections"]["offers"], [])


class TestLastDiscoveryRoundTrip(unittest.TestCase):
    def test_write_catalog_preserves_last_discovery_at(self):
        # run_adapters loads previous entries from the written catalog;
        # if write_catalog strips the stamp, every sweep re-stamps and
        # staleness never triggers (found live 2026-12-16).
        import json
        import tempfile

        catalog = {
            "provider_models": [],
            "keyless_endpoints": [],
            "providers_catalog": [{
                "provider_id": "tokenrouter",
                "name": "TokenRouter",
                "base_url": "https://api.tokenrouter.com/v1",
                "verification_status": "live_probed",
                "last_discovery_at": 1797000000,
                "models": [{"id": "m1"}],
            }],
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "catalog.json"
            with mock.patch.object(config, "CATALOG_PATH", path):
                publishers.write_catalog(catalog, {})
            written = json.loads(path.read_text())
        entry = written["providers_catalog"][0]
        self.assertEqual(entry["last_discovery_at"], 1797000000)


if __name__ == "__main__":
    unittest.main()
