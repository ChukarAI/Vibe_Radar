"""Third-pass regression tests for Vibe Radar.

Run: python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import time
import types as pytypes
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from src import config, extractor, publishers, verifier  # noqa: E402
from src import main as radar_main  # noqa: E402


def make_resp(status=200, payload=None, text=None):
    r = mock.Mock()
    r.status_code = status
    if text is not None:
        r.text = text
        r.json.side_effect = ValueError("not json")
    else:
        r.text = json.dumps(payload)
        r.json.return_value = payload
    return r


OK_PROBE = {"outcome": "ok", "supports_tools": True}


def make_deal(mid, source="openrouter"):
    return {
        "provider": mid.split("/")[0], "model_id": mid.split("/")[1].removesuffix(":free"),
        "deal_type": "free_tier", "routable": True, "openrouter_id": mid,
        "claim_url": f"https://openrouter.ai/{mid}", "summary": "s",
        "social_post": "s", "source": source,
    }


EMPTY_AFFILIATES = {"url_params": {}, "sponsored": []}


def make_post(pid, url, title="t", text="body", source="x"):
    return {"id": pid, "source": source, "title": title, "url": url, "text": text, "score": 1}


class TestResponseOutcome(unittest.TestCase):
    def test_malformed_choices_is_transient(self):
        r = make_resp(200, {"choices": ["not-a-dict"]})
        self.assertEqual(verifier._response_outcome(r), "transient")

    def test_empty_choices_is_transient(self):
        r = make_resp(200, {"choices": []})
        self.assertEqual(verifier._response_outcome(r), "transient")

    def test_valid_choices_is_ok(self):
        r = make_resp(200, {"choices": [{"message": {"content": "pong"}}]})
        self.assertEqual(verifier._response_outcome(r), "ok")

    def test_error_string_code_404_dead(self):
        r = make_resp(200, {"error": {"code": "404", "message": "missing"}})
        self.assertEqual(verifier._response_outcome(r), "dead")

    def test_error_string_code_401_auth(self):
        r = make_resp(200, {"error": {"code": "401", "message": "bad key"}})
        self.assertEqual(verifier._response_outcome(r), "auth")

    def test_non_200_402_is_auth_not_dead(self):
        r = make_resp(402, {"error": {"message": "out of credits"}})
        self.assertEqual(verifier._response_outcome(r), "auth")

    def test_non_200_404_dead(self):
        r = make_resp(404, {"error": {"message": "no endpoints"}})
        self.assertEqual(verifier._response_outcome(r), "dead")


class TestClassify(unittest.TestCase):
    def test_402_is_auth_not_dead(self):
        self.assertEqual(verifier._classify(402, "out of credits"), "auth")

    def test_401_is_auth(self):
        self.assertEqual(verifier._classify(401, "bad key"), "auth")

    def test_404_is_dead(self):
        self.assertEqual(verifier._classify(404, "not found"), "dead")

    def test_429_is_transient(self):
        self.assertEqual(verifier._classify(429, "rate limited"), "transient")


class TestToolProbe(unittest.TestCase):
    def test_malformed_choices_does_not_crash(self):
        live = make_resp(200, {"choices": [{"message": {"content": "pong"}}]})
        bad = make_resp(200, {"choices": ["not-a-dict"]})
        with mock.patch.object(verifier.requests, "post", side_effect=[live, bad]):
            r = verifier.probe_model("a/b:free", "k")
        self.assertEqual(r["outcome"], "ok")
        self.assertIsNone(r["supports_tools"])

    def test_actual_tool_call_detected(self):
        live = make_resp(200, {"choices": [{"message": {"content": "pong"}}]})
        call = make_resp(200, {"choices": [{"message": {"tool_calls": [
            {"id": "1", "type": "function", "function": {"name": "get_time", "arguments": "{}"}}
        ]}}]})
        with mock.patch.object(verifier.requests, "post", side_effect=[live, call]):
            r = verifier.probe_model("a/b:free", "k")
        self.assertTrue(r["supports_tools"])

    def test_tool_400_sets_false(self):
        live = make_resp(200, {"choices": [{"message": {"content": "pong"}}]})
        bad = make_resp(400, {"error": {"message": "tools unsupported"}})
        with mock.patch.object(verifier.requests, "post", side_effect=[live, bad]):
            r = verifier.probe_model("a/b:free", "k")
        self.assertFalse(r["supports_tools"])

    def test_uses_probe_timeout(self):
        captured = []
        live = make_resp(200, {"choices": [{"message": {"content": "pong"}}]})
        def fake_post(url, headers=None, json=None, timeout=None):
            captured.append(timeout)
            return live
        with mock.patch.object(verifier.requests, "post", side_effect=fake_post):
            verifier.probe_model("a/b:free", "k")
        self.assertTrue(all(t == config.PROBE_TIMEOUT for t in captured))
        self.assertLessEqual(config.PROBE_TIMEOUT, config.HTTP_TIMEOUT)


class TestVerifyNewDeals(unittest.TestCase):
    def test_auth_aborts_and_holds_all(self):
        deals = [make_deal("a/b:free"), make_deal("c/d:free")]
        with mock.patch.object(verifier, "probe_model", return_value={"outcome": "auth", "supports_tools": None}):
            v, r = verifier.verify_new_deals(deals, "k")
        self.assertEqual(v, [])
        self.assertEqual(r, deals)

    def test_402_holds_all_non_destructive(self):
        deals = [make_deal("a/b:free")]
        with mock.patch.object(verifier, "probe_model", return_value={"outcome": "auth", "supports_tools": None}):
            v, r = verifier.verify_new_deals(deals, "k")
        self.assertEqual(v, [])
        self.assertEqual(r, deals)

    def test_dead_drops(self):
        deals = [make_deal("a/b:free")]
        with mock.patch.object(verifier, "probe_model", return_value={"outcome": "dead", "supports_tools": None}):
            v, r = verifier.verify_new_deals(deals, "k")
        self.assertEqual(v, [])
        self.assertEqual(r, [])

    def test_ok_publishes(self):
        deals = [make_deal("a/b:free")]
        with mock.patch.object(verifier, "probe_model", return_value=OK_PROBE):
            v, r = verifier.verify_new_deals(deals, "k")
        self.assertEqual(len(v), 1)
        self.assertGreater(v[0]["last_verified"], 0)
        self.assertEqual(r, [])

    def test_no_key_holds_routable(self):
        deals = [make_deal("a/b:free")]
        v, r = verifier.verify_new_deals(deals, "")
        self.assertEqual(v, [])
        self.assertEqual(r, deals)

    def test_deadline_past_holds_all(self):
        deals = [make_deal(f"p{i}/m:free") for i in range(5)]
        with mock.patch.object(verifier, "probe_model", return_value=OK_PROBE):
            v, r = verifier.verify_new_deals(deals, "k", deadline=time.time() - 1)
        self.assertEqual(v, [])
        self.assertEqual(r, deals)

    def test_no_deadline_verifies_all(self):
        deals = [make_deal(f"p{i}/m:free") for i in range(3)]
        with mock.patch.object(verifier, "probe_model", return_value=OK_PROBE):
            v, r = verifier.verify_new_deals(deals, "k", deadline=None)
        self.assertEqual(len(v), 3)
        self.assertEqual(r, [])


class TestReverifyCatalog(unittest.TestCase):
    def _catalog(self):
        return {"provider_models": [
            {"id": "a/b:free", "provider": "a", "model_id": "b", "deal_type": "free_tier",
             "context_length": 8000, "supports_tools": True, "claim_url": "https://openrouter.ai/a/b:free",
             "summary": "s", "added_at": 1, "last_verified": 1},
        ], "keyless_endpoints": []}

    def _state(self, strikes=None):
        return {"posts": {}, "entities": {}, "strikes": strikes or {}, "baseline_complete": True, "keyless_seeded": []}

    def test_auth_keeps_catalog_and_strikes(self):
        cat = self._catalog()
        state = self._state({"a/b:free": 2})
        with mock.patch.object(verifier, "probe_model", return_value={"outcome": "auth", "supports_tools": None}):
            updated, expired = verifier.reverify_catalog(cat, state, "k")
        self.assertEqual(len(updated["provider_models"]), 1)
        self.assertEqual(expired, [])
        self.assertEqual(state["strikes"], {"a/b:free": 2})

    def test_402_keeps_catalog_non_expiry(self):
        cat = self._catalog()
        state = self._state({"a/b:free": 2})
        with mock.patch.object(verifier, "probe_model", return_value={"outcome": "auth", "supports_tools": None}):
            updated, expired = verifier.reverify_catalog(cat, state, "k")
        self.assertEqual(len(updated["provider_models"]), 1)
        self.assertEqual(expired, [])
        self.assertEqual(state["strikes"], {"a/b:free": 2})

    def test_dead_expires(self):
        cat = self._catalog()
        state = self._state()
        with mock.patch.object(verifier, "probe_model", return_value={"outcome": "dead", "supports_tools": None}):
            updated, expired = verifier.reverify_catalog(cat, state, "k")
        self.assertEqual(updated["provider_models"], [])
        self.assertEqual(len(expired), 1)
        self.assertEqual(expired[0]["reason"], "probe_dead")


class TestImportGuard(unittest.TestCase):
    def test_missing_genai_is_non_fatal(self):
        posts = [{"id": "x", "source": "hn", "title": "free ai credits", "url": "u", "text": "free", "ts": 0}]
        state = {"posts": {}, "entities": {}, "strikes": {}, "baseline_complete": False, "keyless_seeded": []}
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=True), \
             mock.patch.dict(sys.modules, {"google": None, "google.genai": None, "google.genai.types": None}):
            deals, processed = extractor.extract_deals(posts, state)
        self.assertEqual(deals, [])
        self.assertEqual(processed, [])


class TestCatalogSchema(unittest.TestCase):
    def test_emits_remote_catalog_schema(self):
        provider_models = [
            {"id": "a/b:free", "provider": "a", "model_id": "b", "deal_type": "free_tier",
             "context_length": 8000, "supports_tools": True, "claim_url": "https://openrouter.ai/a/b:free",
             "summary": "s", "added_at": 1, "last_verified": 1},
            {"id": "deepseek/deepseek-chat:free", "provider": "deepseek", "model_id": "deepseek-chat",
             "deal_type": "free_tier", "context_length": 64000, "supports_tools": False,
             "claim_url": "https://openrouter.ai/deepseek/deepseek-chat:free", "summary": "s"},
            {"id": "meta-llama/llama-3.3-70b-dev:free", "provider": "meta-llama", "model_id": "llama-3.3-70b-dev",
             "deal_type": "free_tier", "context_length": 128000, "supports_tools": False,
             "claim_url": "https://openrouter.ai/meta-llama/llama-3.3-70b-dev:free", "summary": "s"},
            {"id": "mistralai/codestral-latest:free", "provider": "mistralai", "model_id": "codestral-latest",
             "deal_type": "free_tier", "context_length": 32000, "supports_tools": True,
             "claim_url": "https://openrouter.ai/mistralai/codestral-latest:free", "summary": "s"},
            {"id": "qwen/qwen3-coder:free", "provider": "qwen", "model_id": "qwen3-coder",
             "deal_type": "free_tier", "context_length": 256000, "supports_tools": True,
             "claim_url": "https://openrouter.ai/qwen/qwen3-coder:free", "summary": "s"},
            {"id": "nvidia/nemotron-3.5-super-vl:free", "provider": "nvidia",
             "model_id": "nemotron-3.5-super-vl", "deal_type": "free_tier",
             "context_length": 1000000, "supports_tools": False,
             "supports_vision": True,
             "claim_url": "https://openrouter.ai/nvidia/nemotron-3.5-super-vl:free",
             "summary": "s"},
        ]
        keyless_endpoints = [
            {"name": "Pollinations Text", "base_url": "https://text.pollinations.ai/openai",
             "check_url": "https://text.pollinations.ai/models", "models": ["openai", "mistral"], "notes": "n"},
            {"name": "Example V1!", "base_url": "https://example.test/v1/",
             "check_url": "https://example.test/models", "models": ["qwen/qwen3-coder"], "notes": "n"},
            {"name": "Ready API", "base_url": "https://ready.test/v1/chat/completions",
             "check_url": "https://ready.test/models", "models": ["deepseek-chat"], "notes": "n"},
        ]
        catalog = {"provider_models": provider_models, "keyless_endpoints": keyless_endpoints}
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            with mock.patch.object(config, "CATALOG_PATH", tmp / "catalog.json"), \
                 mock.patch.object(config, "DOCS_DIR", tmp):
                publishers.write_catalog(catalog, {"url_params": {}, "sponsored": []})
            out = json.loads((tmp / "catalog.json").read_text(encoding="utf-8"))

        self.assertIn("updated_at", out)
        self.assertIn("providers", out)
        # Chain order is the fallback walk order (2026-12-23): proven
        # quality first, so nemotron-3.5-super-vl heads it and the
        # unproven a/b no longer leads on alphabetical order.
        self.assertEqual(out["daily_free_chain"][0],
                         "openrouter/nvidia/nemotron-3.5-super-vl:free")
        self.assertIn("openrouter/a/b:free", out["daily_free_chain"])
        self.assertTrue(all(mid.startswith("openrouter/") for mid in out["daily_free_chain"]))
        self.assertNotIn("a/b:free", out["daily_free_chain"])
        self.assertEqual(len(out["daily_free_chain"]), len(provider_models))

        providers = out["providers"]
        # Legacy providers[] is strictly openrouter now: keyless endpoints
        # must NOT be duplicated here as keyless-* providers (P1-c dedupe).
        self.assertEqual(len(providers), 1)
        self.assertEqual(providers[0]["id"], "openrouter")
        self.assertTrue(all(p["base_url"].endswith("/chat/completions") for p in providers))
        self.assertTrue(all(not p["id"].startswith("keyless-") for p in providers))
        remote_models = {m["id"]: m for m in providers[0]["models"]}
        self.assertEqual(remote_models["a/b:free"], {
            "id": "a/b:free", "context": 8000, "supports_tools": True, "role_hint": "chat",
        })
        self.assertEqual(remote_models["deepseek/deepseek-chat:free"], {
            "id": "deepseek/deepseek-chat:free", "context": 64000,
            "supports_tools": False, "role_hint": "chat",
        })
        for model_id in ("meta-llama/llama-3.3-70b-dev:free", "mistralai/codestral-latest:free", "qwen/qwen3-coder:free"):
            self.assertEqual(remote_models[model_id]["role_hint"], "code")
            self.assertIsInstance(remote_models[model_id]["supports_tools"], bool)
        # Legacy view carries the enriched role: a vision model must
        # not publish as "chat" in the section Router syncs from.
        self.assertEqual(
            remote_models["nvidia/nemotron-3.5-super-vl:free"]["role_hint"],
            "vision")
        # Audit hard-rejects a legacy view that disagrees with
        # provider_models.
        tampered = json.loads(json.dumps(out))
        tampered["providers"][0]["models"][0]["role_hint"] = "vision"
        problems = publishers.audit_catalog(tampered)
        self.assertTrue(any("providers/" in p and "role_hint" in p
                            for p in problems), problems)

        # Keyless models publish as objects (Router contract); endpoint
        # URLs and notes remain unchanged for the portal.
        self.assertIn("provider_models", out)
        self.assertEqual(
            [m["id"] for m in out["keyless_endpoints"][0]["models"]],
            ["openai", "mistral"])
        self.assertTrue(all(
            m["free"] is True and m["price_micros"] == 0
            for ep in out["keyless_endpoints"] for m in ep["models"]))
        self.assertEqual(out["keyless_endpoints"][0]["base_url"], "https://text.pollinations.ai/openai")
        self.assertEqual(out["keyless_endpoints"][1]["base_url"], "https://example.test/v1/")


def _baseline_state(pending):
    return {
        "posts": {}, "entities": {}, "strikes": {},
        "baseline_complete": False, "baseline_pending": sorted(pending),
        "baseline_snapshot_taken": True, "baseline_announced": False,
        "keyless_seeded": [],
    }


class TestSnapshotBaseline(unittest.TestCase):
    def test_snapshot_records_initial_ids_once(self):
        state = _baseline_state([])
        state["baseline_snapshot_taken"] = False
        models = [{"id": "a/b:free"}, {"id": "c/d:free"}]
        radar_main._snapshot_baseline(state, models)
        self.assertEqual(state["baseline_pending"], ["a/b:free", "c/d:free"])
        self.assertTrue(state["baseline_snapshot_taken"])
        # A later fetch must not re-snapshot or resurrect drained models.
        radar_main._snapshot_baseline(state, [{"id": "e/f:free"}])
        self.assertEqual(state["baseline_pending"], ["a/b:free", "c/d:free"])

    def test_new_model_outside_snapshot_is_normal_deal(self):
        # While the baseline is still draining, a model that is NOT in the
        # snapshot must be partitioned as a normal (announced) new deal.
        deals = [make_deal("a/b:free"), make_deal("new/model:free")]
        baseline, new = radar_main._split_baseline_deals(deals, {"a/b:free"})
        self.assertEqual([d["openrouter_id"] for d in baseline], ["a/b:free"])
        self.assertEqual([d["openrouter_id"] for d in new], ["new/model:free"])

    def test_verified_and_dead_exit_pending_and_complete(self):
        state = _baseline_state(["a/b:free", "c/d:free", "e/f:free"])
        verified = [dict(make_deal("a/b:free"), _probe_outcome="ok")]
        # c/d:free is dead (in neither list); e/f:free verified too.
        verified.append(dict(make_deal("e/f:free"), _probe_outcome="ok"))
        radar_main._apply_baseline_outcomes(state, verified, [])
        self.assertEqual(state["baseline_pending"], [])
        self.assertTrue(state["baseline_complete"])

    def test_transient_exits_after_three_strikes(self):
        state = _baseline_state(["a/b:free"])
        retryable = [dict(make_deal("a/b:free"), _probe_outcome="transient")]
        for expected_strikes in (1, 2):
            radar_main._apply_baseline_outcomes(state, [], retryable)
            self.assertEqual(state["baseline_pending"], ["a/b:free"])
            self.assertEqual(state["strikes"], {"a/b:free": expected_strikes})
            self.assertFalse(state["baseline_complete"])
        radar_main._apply_baseline_outcomes(state, [], retryable)
        self.assertEqual(state["baseline_pending"], [])
        self.assertEqual(state["strikes"], {})
        self.assertTrue(state["baseline_complete"])

    def test_auth_holds_without_strikes(self):
        state = _baseline_state(["a/b:free", "c/d:free"])
        retryable = [
            dict(make_deal("a/b:free"), _probe_outcome="auth"),
            make_deal("c/d:free"),  # unprobed tail of an aborted round
        ]
        radar_main._apply_baseline_outcomes(state, [], retryable)
        self.assertEqual(state["baseline_pending"], ["a/b:free", "c/d:free"])
        self.assertEqual(state["strikes"], {})
        self.assertFalse(state["baseline_complete"])

    def test_missing_key_holds_all_without_strikes(self):
        state = _baseline_state(["a/b:free"])
        retryable = [make_deal("a/b:free")]  # no probe outcome recorded
        radar_main._apply_baseline_outcomes(state, [], retryable, hold_all=True)
        self.assertEqual(state["baseline_pending"], ["a/b:free"])
        self.assertEqual(state["strikes"], {})


class TestReverifyAgeAware(unittest.TestCase):
    def _catalog(self, last_verified):
        return {"provider_models": [
            {"id": "a/b:free", "provider": "a", "model_id": "b", "deal_type": "free_tier",
             "context_length": 8000, "supports_tools": True, "claim_url": "https://openrouter.ai/a/b:free",
             "summary": "s", "added_at": 1, "last_verified": last_verified},
        ], "keyless_endpoints": []}

    def _state(self):
        return {"posts": {}, "entities": {}, "strikes": {}, "baseline_complete": True, "keyless_seeded": []}

    def test_fresh_entry_skips_probe(self):
        cat = self._catalog(int(time.time()))
        with mock.patch.object(verifier, "probe_model") as probe:
            updated, expired = verifier.reverify_catalog(cat, self._state(), "k")
        probe.assert_not_called()
        self.assertEqual(len(updated["provider_models"]), 1)
        self.assertEqual(expired, [])

    def test_stale_entry_is_probed(self):
        cat = self._catalog(int(time.time()) - config.REVERIFY_INTERVAL_SECS - 60)
        with mock.patch.object(verifier, "probe_model", return_value={"outcome": "ok", "supports_tools": None}) as probe:
            updated, expired = verifier.reverify_catalog(cat, self._state(), "k")
        probe.assert_called_once()
        self.assertEqual(len(updated["provider_models"]), 1)


class TestRefreshMetadata(unittest.TestCase):
    def test_probe_verified_false_is_preserved(self):
        catalog = {"provider_models": [
            {"id": "a/b:free", "context_length": 1, "supports_tools": False},
        ], "keyless_endpoints": []}
        models = [{"id": "a/b:free", "context_length": 999, "supports_tools": True}]
        radar_main._refresh_metadata(catalog, models)
        entry = catalog["provider_models"][0]
        self.assertFalse(entry["supports_tools"])
        self.assertEqual(entry["context_length"], 999)

    def test_none_supports_tools_filled_from_metadata(self):
        catalog = {"provider_models": [
            {"id": "a/b:free", "context_length": 1, "supports_tools": None},
        ], "keyless_endpoints": []}
        models = [{"id": "a/b:free", "context_length": 999, "supports_tools": True}]
        radar_main._refresh_metadata(catalog, models)
        self.assertTrue(catalog["provider_models"][0]["supports_tools"])


class TestParseApiKeys(unittest.TestCase):
    def test_reverify_interval_is_24h(self):
        self.assertEqual(config.REVERIFY_INTERVAL_SECS, 86400)

    def test_single_key_backward_compatible(self):
        self.assertEqual(config.parse_api_keys("abc"), ["abc"])

    def test_comma_separated_with_whitespace(self):
        self.assertEqual(config.parse_api_keys(" k1 ,k2,  k3 "), ["k1", "k2", "k3"])

    def test_empty_and_none(self):
        self.assertEqual(config.parse_api_keys(""), [])
        self.assertEqual(config.parse_api_keys(None), [])
        self.assertEqual(config.parse_api_keys(" , ,"), [])


def _chat_response(payload_obj, status=200):
    resp = mock.Mock()
    resp.status_code = status
    resp.json.return_value = {"choices": [{"message": {"content": json.dumps(payload_obj)}}]}
    resp.text = ""
    return resp


class TestExtractorFallbackLayers(unittest.TestCase):
    def _posts(self):
        return [make_post("p1", "https://x.com/a/status/1", "Free API deal")]

    def _state(self):
        return {"posts": {}, "entities": {}, "strikes": {}, "baseline_complete": True, "keyless_seeded": []}

    def test_reasoning_effort_400_retry_without_field(self):
        bad = mock.Mock(status_code=400, text="bad request")
        good = _chat_response({"deals": []})
        with mock.patch.object(extractor.requests, "post", side_effect=[bad, good]) as post:
            parsed = extractor._openai_compat_extract(config.NVIDIA_CHAT_URL, "k", "m", "prompt")
        self.assertEqual(parsed, {"deals": []})
        self.assertEqual(post.call_count, 2)
        self.assertIn("reasoning_effort", post.call_args_list[0].kwargs["json"])
        self.assertNotIn("reasoning_effort", post.call_args_list[1].kwargs["json"])

    def test_layer_order_gemini_then_nvidia_then_mistral(self):
        calls = []
        deal_json = {"deals": [{
            "provider": "Mistral", "model_id": "", "deal_type": "credits",
            "routable": False, "claim_url": "https://console.mistral.ai/",
            "summary": "Credits.", "social_post": "Credits https://console.mistral.ai/",
        }]}
        def fake_gemini(prompt, keys):
            calls.append("gemini")
            return None
        def fake_layer(prompt, layer, url, chain, keys):
            calls.append(layer.lower())
            return deal_json if layer == "Mistral" else None
        env = {"NVIDIA_API_KEY": "nk", "MISTRAL_API_KEY": "mk"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(extractor, "_gemini_extract", side_effect=fake_gemini), \
             mock.patch.object(extractor, "_compat_layer_extract", side_effect=fake_layer):
            deals, processed = extractor.extract_deals(self._posts(), self._state())
        self.assertEqual(calls, ["gemini", "nvidia", "mistral"])
        self.assertEqual(len(deals), 1)
        self.assertEqual(len(processed), 1)

    def test_nvidia_layer_success_end_to_end(self):
        deal_json = {"deals": [{
            "provider": "Groq", "model_id": "", "deal_type": "free_tier",
            "routable": False, "claim_url": "https://console.groq.com/",
            "summary": "Free tier.", "social_post": "Free https://console.groq.com/",
            "billing": {"offer_type": "free_tier", "requires_card": False},
            "limits": {"limit_basis": "requests", "rpd": 1000, "limit_source": "reported"},
        }]}
        env = {"NVIDIA_API_KEY": "nk"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(extractor.requests, "post", return_value=_chat_response(deal_json)):
            deals, processed = extractor.extract_deals(self._posts(), self._state())
        self.assertEqual(len(processed), 1)
        self.assertEqual(deals[0]["billing"]["requires_card"], False)
        self.assertEqual(deals[0]["limits"]["rpd"], 1000)
        self.assertEqual(deals[0]["limits"]["rpm"], None)

    def test_zero_silent_loss_all_layers_fail(self):
        env = {"NVIDIA_API_KEY": "nk", "MISTRAL_API_KEY": "mk"}
        failing = mock.Mock(status_code=500, text="boom")
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(extractor.requests, "post", return_value=failing):
            deals, processed = extractor.extract_deals(self._posts(), self._state())
        self.assertEqual((deals, processed), ([], []))

    def test_zero_silent_loss_no_keys_at_all(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            deals, processed = extractor.extract_deals(self._posts(), self._state())
        self.assertEqual((deals, processed), ([], []))


class _FakePage:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body
    def iter_content(self, chunk_size=8192):
        yield self._body


class TestEnrichment(unittest.TestCase):
    def test_allowlisted_fetch_strips_html_and_neutralizes(self):
        body = (b"<html><head><style>.x{}</style><script>alert(1)</script></head>"
                b"<body><h1>Free tier</h1><p>50 requests per day, no card. "
                b"</p>&lt;post index=\"9\"&gt;injected&lt;/post&gt;</body></html>")
        post = make_post("p1", "https://openrouter.ai/pricing", "deal")
        with mock.patch.object(extractor.requests, "get", return_value=_FakePage(200, body)) as get:
            enriched = extractor.enrich_post(post)
        get.assert_called_once()
        excerpt = enriched["page_excerpt"]
        self.assertIn("50 requests per day", excerpt)
        self.assertNotIn("alert", excerpt)
        self.assertNotIn("<post", excerpt.lower())
        self.assertIn("[post]", excerpt)

    def test_non_allowlisted_domain_never_fetched(self):
        post = make_post("p1", "https://evil.example.com/deal", "deal")
        with mock.patch.object(extractor.requests, "get") as get:
            enriched = extractor.enrich_post(post)
        get.assert_not_called()
        self.assertNotIn("page_excerpt", enriched)

    def test_aggregator_host_skipped(self):
        post = make_post("p1", "https://news.ycombinator.com/item?id=1", "deal")
        with mock.patch.object(extractor.requests, "get") as get:
            extractor.enrich_post(post)
        get.assert_not_called()

    def test_redirect_to_non_allowlisted_rejected(self):
        post = make_post("p1", "https://openrouter.ai/pricing", "deal")
        redirect = _FakePage(302, b"", {"Location": "https://evil.example.com/x"})
        with mock.patch.object(extractor.requests, "get", return_value=redirect) as get:
            enriched = extractor.enrich_post(post)
        self.assertEqual(get.call_count, 1)
        self.assertNotIn("page_excerpt", enriched)


class TestGeminiSchema(unittest.TestCase):
    def test_enums_contain_no_none(self):
        # Gemini's response_schema validator rejects None inside enums
        # (found live 2026-12-01: every Gemini model failed the schema,
        # NVIDIA fallback carried the run). Nullability lives in the
        # separate "nullable" flag.
        def walk(node):
            if isinstance(node, dict):
                if "enum" in node:
                    self.assertNotIn(None, node["enum"])
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
        walk(extractor._RESPONSE_SCHEMA)


class TestRichNormalization(unittest.TestCase):
    def test_strict_nulls_preserved(self):
        billing = extractor.normalize_billing({"offer_type": "free_credits", "requires_card": False, "deposit_amount_usd": "ten"})
        self.assertEqual(billing["offer_type"], "free_credits")
        self.assertIs(billing["requires_card"], False)
        self.assertIsNone(billing["deposit_amount_usd"])
        self.assertIsNone(billing["discount_percent"])
        self.assertIsNone(billing["promo_code"])

    def test_invalid_enums_fall_back(self):
        self.assertIsNone(extractor.normalize_billing({"offer_type": "bogus"})["offer_type"])
        limits = extractor.normalize_limits({"limit_basis": "bogus", "limit_source": "vibes", "rpm": 50})
        self.assertEqual(limits["limit_basis"], "unknown")
        self.assertIsNone(limits["limit_source"])
        self.assertEqual(limits["rpm"], 50)
        self.assertIsNone(limits["rpd"])

    def test_tiers_require_condition(self):
        tiers = extractor.normalize_tiers([
            {"condition": "with card", "credits_usd": 50},
            {"credits_usd": 5},
            "junk",
            {"condition": "no card", "credits_usd": 1, "rpd": 50},
        ])
        self.assertEqual(len(tiers), 2)
        self.assertEqual(tiers[1]["rpd"], 50)
        self.assertIsNone(tiers[0]["rpm"])


class TestMultiKeyVerifier(unittest.TestCase):
    def test_rotation_on_auth_then_success(self):
        deals = [make_deal("a/b:free")]
        probes = [
            {"outcome": "auth", "supports_tools": None},
            {"outcome": "ok", "supports_tools": True},
        ]
        seen_keys = []
        def fake_probe(model_id, key):
            seen_keys.append(key)
            return probes.pop(0)
        with mock.patch.object(verifier, "probe_model", side_effect=fake_probe):
            verified, retryable = verifier.verify_new_deals(deals, "k1,k2")
        self.assertEqual(seen_keys, ["k1", "k2"])
        self.assertEqual(len(verified), 1)
        self.assertEqual(retryable, [])

    def test_all_keys_auth_holds_without_publishing(self):
        deals = [make_deal("a/b:free"), make_deal("c/d:free")]
        auth = {"outcome": "auth", "supports_tools": None}
        with mock.patch.object(verifier, "probe_model", return_value=auth):
            verified, retryable = verifier.verify_new_deals(deals, "k1,k2")
        self.assertEqual(verified, [])
        self.assertEqual(len(retryable), 2)

    def test_measured_rate_limit_headers(self):
        resp = mock.Mock(status_code=200, text="ok")
        resp.headers = {"x-ratelimit-limit-requests": "50", "x-ratelimit-limit-tokens": "200000"}
        resp.json.return_value = {"choices": [{"message": {"content": "ok", "tool_calls": [{"id": "1"}]}}]}
        with mock.patch.object(verifier.requests, "post", return_value=resp):
            result = verifier.probe_model("a/b:free", "k")
        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["measured_limits"], {"rpm": 50, "tpm": 200000, "limit_source": "measured"})

    def test_measured_merge_fills_nulls_only(self):
        limits = {"limit_basis": "requests", "rpm": 20, "limit_source": "docs"}
        merged = extractor.merge_measured_limits(limits, {"rpm": 50, "tpm": 900, "limit_source": "measured"})
        self.assertEqual(merged["rpm"], 20)       # documented value wins
        self.assertEqual(merged["tpm"], 900)      # gap filled by measurement
        self.assertEqual(merged["limit_source"], "docs")


class TestTransparentAffiliates(unittest.TestCase):
    AFF = {"url_params": {"openrouter.ai": {"utm_source": "radar"}}, "sponsored": []}

    def test_affiliate_record_fields(self):
        record = publishers._deal_record(make_deal("a/b:free"), self.AFF)
        self.assertIn("utm_source=radar", record["claim_url"])
        self.assertNotIn("utm_source", record["direct_url"])
        self.assertTrue(record["has_affiliate"])

    def test_no_affiliate_record_fields(self):
        record = publishers._deal_record(make_deal("a/b:free"), EMPTY_AFFILIATES)
        self.assertEqual(record["claim_url"], record["direct_url"])
        self.assertFalse(record["has_affiliate"])


class TestDiscordPublisher(unittest.TestCase):
    def _record_deal(self):
        deal = make_deal("a/b:free")
        deal["billing"] = {"offer_type": "free_tier", "requires_card": False,
                           "requires_deposit": True, "deposit_amount_usd": 10,
                           "discount_percent": None, "promo_code": None}
        deal["tiers"] = []
        deal["limits"] = {"limit_basis": "requests", "rpm": None, "rpd": 50,
                          "rpw": None, "rpmo": None, "tpm": None, "tpd": None,
                          "tpw": None, "tpmo": None, "concurrency": None,
                          "reset_window": "utc_midnight", "limit_source": "reported"}
        return deal

    def test_embed_includes_direct_link_when_affiliated(self):
        record = publishers._deal_record(self._record_deal(), TestTransparentAffiliates.AFF)
        embed = publishers._discord_embed(record)
        blob = json.dumps(embed)
        self.assertIn("Direct link (no ref)", blob)
        self.assertIn("No Card", blob)
        # Routable OpenRouter deals state docs billing (no deposit),
        # overriding the extractor deal's reported billing.
        self.assertIn("No Deposit", blob)
        self.assertNotIn("Deposit $10", blob)
        self.assertIn("50 RPD", blob)

    def test_embed_omits_direct_link_when_clean(self):
        record = publishers._deal_record(self._record_deal(), EMPTY_AFFILIATES)
        embed = publishers._discord_embed(record)
        self.assertNotIn("Direct link (no ref)", json.dumps(embed))

    def test_429_retry_after_single_retry(self):
        r429 = mock.Mock(status_code=429, text="rate limited")
        r429.json.return_value = {"retry_after": 0}
        r204 = mock.Mock(status_code=204, text="")
        env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(publishers.requests, "post", side_effect=[r429, r204]) as post, \
             mock.patch.object(publishers.time, "sleep"):
            publishers.publish_discord([self._record_deal()], EMPTY_AFFILIATES)
        self.assertEqual(post.call_count, 2)

    def test_no_webhook_is_quiet_noop(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(publishers.requests, "post") as post:
            publishers.publish_discord([self._record_deal()], EMPTY_AFFILIATES)
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()