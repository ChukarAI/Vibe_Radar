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
        tmp = Path(tempfile.mkdtemp())
        catalog = {"provider_models": [
            {"id": "a/b:free", "provider": "a", "model_id": "b", "deal_type": "free_tier",
             "context_length": 8000, "supports_tools": True, "claim_url": "https://openrouter.ai/a/b:free",
             "summary": "s", "added_at": 1, "last_verified": 1},
        ], "keyless_endpoints": [
            {"name": "Pollinations", "base_url": "https://text.pollinations.ai/openai",
             "check_url": "https://text.pollinations.ai/models", "models": ["openai"], "notes": "n"},
        ]}
        with mock.patch.object(config, "CATALOG_PATH", tmp / "catalog.json"), \
             mock.patch.object(config, "DOCS_DIR", tmp):
            publishers.write_catalog(catalog, {"url_params": {}, "sponsored": []})
        out = json.loads((tmp / "catalog.json").read_text(encoding="utf-8"))
        self.assertIn("updated_at", out)
        self.assertIn("providers", out)
        self.assertIn("daily_free_chain", out)
        self.assertIn("a/b:free", out["daily_free_chain"])
        self.assertEqual(out["providers"][0]["id"], "openrouter")
        self.assertEqual(out["providers"][0]["base_url"], config.OPENROUTER_CHAT_URL)
        # Legacy fields preserved for portal
        self.assertIn("provider_models", out)
        self.assertIn("keyless_endpoints", out)


if __name__ == "__main__":
    unittest.main()