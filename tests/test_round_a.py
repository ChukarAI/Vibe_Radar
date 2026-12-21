"""Round A tests: adapters, trust tiers, identity check, catalog_only
offers, Bluesky, and the backward-compatibility firewall that keeps
Vibe Router's OpenRouter-only arrays clean."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, extractor, multi, publishers, verifier  # noqa: E402
from src.adapters.base import ProviderSpec  # noqa: E402
from src.adapters.offers import AiHubMixAdapter  # noqa: E402
from src.adapters.wave1 import (  # noqa: E402
    CloudflareAdapter,
    GroqAdapter,
    RequestyAdapter,
    TokenRouterAdapter,
    ZaiAdapter,
)

AFFILIATES = {"url_params": {}, "sponsored": []}
NOW = int(time.time())


def _ok_payload(model="m", prompt_tokens=3):
    return {
        "model": model,
        "choices": [{"message": {"content": "pong"}}],
        "usage": {"prompt_tokens": prompt_tokens},
    }


class TestBackwardCompat(unittest.TestCase):
    def test_wave1_models_never_leak_into_router_arrays(self):
        catalog = {
            "provider_models": [{
                "id": "openai/gpt-x:free", "provider": "openai", "model_id": "gpt-x",
                "deal_type": "free_tier", "context_length": 1000, "supports_tools": True,
                "claim_url": "https://openrouter.ai/openai/gpt-x:free", "summary": "s",
                "added_at": NOW, "last_verified": NOW,
            }],
            "keyless_endpoints": [],
            "providers_catalog": [{
                "provider_id": "groq", "name": "Groq",
                "base_url": "https://api.groq.com/openai/v1", "trust_tier": "A",
                "access_section": "truly_free", "requires_key": True,
                "claim_url": "https://console.groq.com",
                "verification_status": "live_probed",
                "models": [{
                    "id": "openai/gpt-oss-120b", "context_length": 131072,
                    "supports_tools": True, "role_hint": "chat",
                    "identity": "verified", "identity_checked_at": NOW,
                    "identity_notes": None, "added_at": NOW, "last_verified": NOW,
                    "last_probe_at": NOW, "last_probe_outcome": "ok",
                    "probe_ok": 1, "probe_total": 1,
                }],
            }],
        }
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                 mock.patch.object(config, "CATALOG_PATH", docs / "catalog.json"):
                publishers.write_catalog(catalog, AFFILIATES)
                out = json.loads((docs / "catalog.json").read_text())
        self.assertEqual([m["id"] for m in out["provider_models"]], ["openai/gpt-x:free"])
        self.assertEqual(out["daily_free_chain"], ["openrouter/openai/gpt-x:free"])
        self.assertEqual([p["id"] for p in out["providers"]], ["openrouter"])
        self.assertEqual(
            [m["id"] for p in out["providers"] for m in p["models"]],
            ["openai/gpt-x:free"],
        )
        groq = [p for p in out["providers_catalog"] if p["provider_id"] == "groq"]
        self.assertEqual(len(groq), 1)
        self.assertEqual(groq[0]["models"][0]["id"], "openai/gpt-oss-120b")
        self.assertEqual(groq[0]["models"][0]["identity"], "verified")
        self.assertNotIn("openai/gpt-oss-120b", [m["id"] for m in out["provider_models"]])


class TestFreeMarkers(unittest.TestCase):
    def test_requesty_top_level_zero_price_only(self):
        payload = {"data": [
            {"id": "free/one", "input_price": 0.0, "output_price": 0.0},
            {"id": "paid/two", "input_price": 0.1, "output_price": 0.0},
            {"id": "nested/three", "pricing": {"prompt": "0", "completion": "0"}},
        ]}
        with mock.patch.dict(os.environ, {"REQUESTY_API_KEY": "k"}):
            adapter = RequestyAdapter()
        with mock.patch.object(adapter, "get_json", return_value=(200, payload)):
            ids = [m["id"] for m in adapter.discover()]
        self.assertEqual(ids, ["free/one"])

    def test_tokenrouter_pricing_zero_rows(self):
        # New-API semantics: quota_type 1 = per-call (free iff price 0);
        # quota_type 0 = token-billed (free iff ratio 0; price is a
        # placeholder). Verified against TokenRa's live payload shape.
        payload = {"data": [
            {"model_name": "free-call", "model_price": 0, "model_ratio": 3, "quota_type": 1},
            {"model_name": "free-token", "model_price": 9, "model_ratio": 0, "quota_type": 0},
            {"model_name": "token-billed", "model_price": 0, "model_ratio": 1.5, "quota_type": 0},
            {"model_name": "paid-call", "model_price": 2.5, "model_ratio": 0, "quota_type": 1},
            {"model_name": "legacy-both-zero", "model_price": "0", "model_ratio": "0"},
        ]}
        self.assertEqual(
            TokenRouterAdapter._zero_priced_names(payload),
            {"free-call", "free-token", "legacy-both-zero"},
        )

    def test_groq_sends_browser_user_agent(self):
        captured = {}

        class FakeResp:
            status_code = 200
            def json(self):
                return {"data": [{"id": "openai/gpt-oss-120b"}]}

        def fake_get(url, headers=None, timeout=None):
            captured.update(headers or {})
            return FakeResp()

        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "k"}):
            adapter = GroqAdapter()
        with mock.patch("src.adapters.base.requests.get", side_effect=fake_get):
            models = adapter.discover()
        self.assertEqual(captured.get("User-Agent"), config.BROWSER_USER_AGENT)
        self.assertEqual([m["id"] for m in models], ["openai/gpt-oss-120b"])

    def test_zai_429_overload_is_transient_not_dead(self):
        with mock.patch.dict(os.environ, {"ZAI_API_KEY": "k"}):
            adapter = ZaiAdapter()
        with mock.patch.object(
            adapter, "post_chat",
            return_value=(429, {"error": {"code": "1305", "message": "overloaded"}}, 12, {}),
        ):
            result = adapter.probe("glm-4.5-flash")
        self.assertEqual(result["outcome"], "transient")


class _StubAdapter:
    def __init__(self, spec, probe_result=None, canary_answers=None):
        self.spec = spec
        self._probe_result = probe_result or {"outcome": "ok", "supports_tools": True,
                                              "measured_limits": {}, "quota": False,
                                              "latency_ms": 50, "echoed_model": None,
                                              "prompt_tokens": 2}
        self.probe_calls = []
        self.chat_calls = []
        self._canary_answers = canary_answers

    def probe(self, model_id):
        self.probe_calls.append(model_id)
        result = dict(self._probe_result)
        result["echoed_model"] = model_id
        return result

    def chat_once(self, model_id, prompt, max_tokens=64):
        self.chat_calls.append(prompt)
        if self._canary_answers:
            return self._canary_answers(prompt)
        # Answer whichever rotating canary set the verifier picked this week.
        if "17 + 25" in prompt:
            text = "42"
        elif "8 * 7" in prompt:
            text = "56"
        elif "100 - 37" in prompt:
            text = "63"
        elif "Red Planet" in prompt:
            text = "Mars"
        elif "chemical symbol for gold" in prompt:
            text = "Au"
        elif "photosynthesis" in prompt:
            text = "carbon dioxide"
        elif "passcode" in prompt:
            text = "ZEBRA-417"
        else:
            text = "The sky is blue because of Rayleigh scattering."
        return "ok", text, max(1, len(prompt) // 4), model_id


def _spec(provider_id="nvidia", tier=None, **kw):
    spec = ProviderSpec(
        provider_id=provider_id, name=provider_id.title(),
        base_url="https://example.invalid/v1", claim_url="https://example.invalid",
        **kw,
    )
    return spec


class TestProbeGovernance(unittest.TestCase):
    def test_nvidia_style_drain_capped_at_six(self):
        spec = _spec("nvidia", reverify_interval_secs=config.REVERIFY_INTERVAL_LARGE_SECS)
        adapter = _StubAdapter(spec)
        entry = {"provider_id": "nvidia", "models": []}
        pstate = {"pending": [], "strikes": {}, "snapshot_taken": False,
                  "baseline_done": False, "last_canary_at": 0}
        discovered = [{"id": f"m{i}", "context_length": 0, "supports_tools": None} for i in range(10)]
        budget = {"remaining": 3}
        multi._run_live(adapter, entry, pstate, discovered, NOW, None, budget)
        self.assertEqual(len(adapter.probe_calls), config.MAX_NEW_PROBES_PER_PROVIDER)
        self.assertEqual(len(entry["models"]), 6)
        self.assertEqual(len(pstate["pending"]), 4)
        self.assertFalse(pstate["baseline_done"])

    def test_cloudflare_canary_cap(self):
        with mock.patch.dict(os.environ, {
            "CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_ACCOUNT_ID": "acc",
        }):
            adapter = CloudflareAdapter()
        payload = {"success": True, "result": [
            {"name": "@cf/meta/llama-3.1-8b-instruct"},
            {"name": "@cf/mistral/mistral-7b-instruct-v0.2-lora"},
            {"name": "@cf/qwen/qwen1.5-14b-chat"},
            {"name": "@cf/microsoft/resnet-50"},
        ]}
        probes = []
        with mock.patch.object(adapter, "get_json", return_value=(200, payload)):
            discovered = adapter.discover()
        self.assertEqual(len(discovered), 3)  # resnet (vision) filtered out

        def fake_probe(model_id):
            probes.append(model_id)
            return {"outcome": "ok", "supports_tools": None, "measured_limits": {},
                    "quota": False, "latency_ms": 40, "echoed_model": model_id,
                    "prompt_tokens": 2}

        entry = {"provider_id": "cloudflare", "models": []}
        pstate = {"pending": [], "strikes": {}, "snapshot_taken": False,
                  "baseline_done": False, "last_canary_at": 0}
        with mock.patch.object(adapter, "probe", side_effect=fake_probe):
            multi._run_canary(adapter, entry, pstate, discovered, NOW)
        self.assertLessEqual(len(probes), 2)
        self.assertEqual(len(entry["models"]), 3)
        self.assertEqual(entry["verification_status"], "live_probed")


class TestIdentityCheck(unittest.TestCase):
    def test_phase1_echo_mismatch_is_suspect(self):
        status, notes = verifier.identity_phase1(
            {"outcome": "ok", "echoed_model": "openai/gpt-4o-mini"},
            "anthropic/claude-sonnet-4.5",
        )
        self.assertEqual(status, "suspect")
        self.assertIn("gpt-4o-mini", notes)

    def test_phase1_free_suffix_and_prefix_differences_ok(self):
        status, _ = verifier.identity_phase1(
            {"outcome": "ok", "echoed_model": "deepseek/deepseek-v4-flash"},
            "deepseek/deepseek-v4-flash:free",
        )
        self.assertEqual(status, "verified")

    def test_phase1_no_echo_is_unknown(self):
        status, _ = verifier.identity_phase1({"outcome": "ok", "echoed_model": None}, "a/b")
        self.assertEqual(status, "unknown")

    def test_phase1_auto_router_echo_is_not_evidence(self):
        # kilo-auto/free echoes the routed model BY DESIGN (live finding,
        # first sweep): it must come back unknown, never suspect.
        status, notes = verifier.identity_phase1(
            {"outcome": "ok", "echoed_model": "baidu/ernie-5.5-flash-preview:free"},
            "kilo-auto/free",
        )
        self.assertEqual(status, "unknown")
        self.assertIsNone(notes)

    def test_phase2_good_canaries_verify(self):
        adapter = _StubAdapter(_spec("tokenharbor"))
        status, _notes, _ev = verifier.identity_phase2(adapter, "some/model", 0)
        self.assertEqual(status, "verified")

    def test_phase2_wrong_canary_is_suspect(self):
        def bad_answers(prompt):
            return "ok", "I do not know", 5, "some/model"
        adapter = _StubAdapter(_spec("tokenharbor"), canary_answers=bad_answers)
        status, notes, _ev = verifier.identity_phase2(adapter, "some/model", 0)
        self.assertEqual(status, "suspect")
        self.assertTrue(notes)

    def test_phase2_inconclusive_is_unknown_never_suspect(self):
        def flaky(prompt):
            return "transient", "", None, None
        adapter = _StubAdapter(_spec("tokenharbor"), canary_answers=flaky)
        status, _, _ev = verifier.identity_phase2(adapter, "some/model", 200000)
        self.assertEqual(status, "unknown")

    def test_phase2_needle_prompt_is_bounded(self):
        seen = {}

        def capture(prompt):
            if len(prompt) > 1000:
                seen["long"] = prompt
            return "ok", "ZEBRA-417 42 mars", 100, "some/model"

        adapter = _StubAdapter(_spec("tokenharbor"), canary_answers=capture)
        verifier.identity_phase2(adapter, "some/model", 200000)
        self.assertIsNotNone(seen["long"])
        haystack = seen["long"].split("\n\nQuestion:")[0]
        self.assertLessEqual(len(haystack), verifier.NEEDLE_MAX_CHARS)

    def test_phase2_budget_cap_blocks_checks(self):
        spec = _spec("tokenharbor")
        adapter = _StubAdapter(spec)
        entry = {"provider_id": "tokenharbor", "models": [{
            "id": "a/b", "context_length": 0, "supports_tools": None,
            "role_hint": "chat", "identity": "unknown", "identity_checked_at": None,
            "identity_notes": None, "added_at": NOW, "last_verified": NOW,
            "billing": {}, "tiers": [], "limits": {},
        }]}
        pstate = {"pending": [], "strikes": {}, "snapshot_taken": True,
                  "baseline_done": True, "last_canary_at": 0}
        budget = {"remaining": 0}
        multi._run_live(adapter, entry, pstate,
                        [{"id": "a/b", "context_length": 0, "supports_tools": None}],
                        NOW, None, budget)
        self.assertEqual(adapter.chat_calls, [])
        # With budget available the weekly check runs and verifies.
        budget = {"remaining": 3}
        multi._run_live(adapter, entry, pstate,
                        [{"id": "a/b", "context_length": 0, "supports_tools": None}],
                        NOW, None, budget)
        self.assertTrue(adapter.chat_calls)
        self.assertEqual(entry["models"][0]["identity"], "verified")


class TestKeylessAuthDrain(unittest.TestCase):
    def test_keyless_auth_is_per_model_not_provider_hold(self):
        # LLM7 live finding: anonymous probing gets 401 on token-only
        # models. With no key configured that must drop just that model
        # and keep draining — never hold the whole provider.
        class KeylessStub(_StubAdapter):
            keys = []

            def probe(self, model_id):
                self.probe_calls.append(model_id)
                if model_id == "gated/model":
                    return {"outcome": "auth", "supports_tools": None,
                            "measured_limits": {}, "quota": False,
                            "latency_ms": 5, "echoed_model": None,
                            "prompt_tokens": None}
                return super().probe(model_id)

        spec = _spec("llm7")
        adapter = KeylessStub(spec)
        entry = {"provider_id": "llm7", "models": []}
        pstate = {"pending": [], "strikes": {}, "snapshot_taken": False,
                  "baseline_done": False, "last_canary_at": 0}
        discovered = [
            {"id": "gated/model", "context_length": 0, "supports_tools": None},
            {"id": "open/model", "context_length": 0, "supports_tools": None},
        ]
        multi._run_live(adapter, entry, pstate, discovered, NOW, None, {"remaining": 0})
        self.assertEqual([m["id"] for m in entry["models"]], ["open/model"])
        self.assertEqual(pstate["pending"], [])


class TestCatalogOnlyOffers(unittest.TestCase):
    def test_aihubmix_syncs_free_subset_without_any_probe(self):
        payload = [
            {"model_id": "gpt-x-free", "pricing": {"input": 0, "output": 0}},
            {"model_id": "gpt-y", "pricing": {"input": 0.5, "output": 1.0}},
            {"model_id": "claude-z-free", "pricing": {"input": 3, "output": 9}},
        ]
        adapter = AiHubMixAdapter()
        with mock.patch.object(adapter, "get_json", return_value=(200, payload)), \
             mock.patch("src.adapters.base.BaseAdapter.post_chat",
                        side_effect=AssertionError("catalog_only must never probe")):
            discovered = adapter.discover()
            entry = {"provider_id": "aihubmix", "models": []}
            multi._run_catalog_only(adapter, entry, discovered, NOW)
        self.assertEqual(
            sorted(m["id"] for m in entry["models"]), ["claude-z-free", "gpt-x-free"]
        )
        self.assertEqual(entry["verification_status"], "catalog_listed")
        for m in entry["models"]:
            self.assertEqual(m["identity"], "unknown")
            self.assertIsNone(m["last_verified"])
        self.assertEqual(adapter.spec.probe_mode, "catalog_only")
        self.assertEqual(adapter.spec.access_section, "card_or_deposit")


class TestBluesky(unittest.TestCase):
    DEAL = {
        "provider": "Groq", "model_id": "gpt-oss-120b", "deal_type": "free_tier",
        "claim_url": "https://console.groq.com", "summary": "Free tier live.",
        "social_post": "", "source": "test",
    }

    def test_record_facets_byte_offsets(self):
        record = publishers._bluesky_record("Deal: https://example.com/x end")
        facet = record["facets"][0]
        raw = record["text"].encode("utf-8")
        start, end = facet["index"]["byteStart"], facet["index"]["byteEnd"]
        self.assertEqual(raw[start:end].decode("utf-8"), "https://example.com/x")
        self.assertEqual(
            facet["features"][0]["$type"], "app.bsky.richtext.facet#link"
        )

    def test_grapheme_cap(self):
        record = publishers._bluesky_record("x " * 400 + "https://example.com")
        self.assertLessEqual(publishers.grapheme_len(record["text"]), 300)

    def test_direct_link_included_when_affiliate(self):
        affiliates = {"url_params": {"groq.com": {"ref": "vr"}}, "sponsored": []}
        texts = publishers._bluesky_texts([self.DEAL], affiliates)
        self.assertIn("Direct (no ref): https://console.groq.com", texts[0])
        self.assertIn("ref=vr", texts[0])

    def test_publish_posts_session_then_record(self):
        calls = []

        class FakeResp:
            def __init__(self, status, payload):
                self.status_code = status
                self._payload = payload
                self.text = ""
            def json(self):
                return self._payload

        def fake_post(url, **kwargs):
            calls.append((url, kwargs.get("json")))
            if "createSession" in url:
                return FakeResp(200, {"accessJwt": "jwt", "did": "did:plc:test"})
            return FakeResp(200, {"uri": "at://post"})

        with mock.patch.dict(os.environ, {
            "BLUESKY_HANDLE": "viberadarai.bsky.social", "BLUESKY_APP_PASSWORD": "app-pass",
        }), mock.patch.object(publishers.requests, "post", side_effect=fake_post):
            publishers.publish_bluesky([self.DEAL], AFFILIATES)
        self.assertEqual(len(calls), 2)
        record_call = calls[1][1]
        self.assertEqual(record_call["repo"], "did:plc:test")
        self.assertEqual(record_call["collection"], "app.bsky.feed.post")
        self.assertEqual(record_call["record"]["$type"], "app.bsky.feed.post")
        self.assertLessEqual(
            publishers.grapheme_len(record_call["record"]["text"]), 300
        )


class TestStateMigration(unittest.TestCase):
    def test_load_state_adds_providers_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.json"
            path.write_text(json.dumps({"posts": {}, "entities": {}, "strikes": {}}))
            with mock.patch.object(config, "SEEN_PATH", path):
                state = extractor.load_state()
        self.assertEqual(state["providers_state"], {})


if __name__ == "__main__":
    unittest.main()
