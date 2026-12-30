"""Internal keyless state + feed reason presence (2026-12-30 audit).

Live: the Pollinations keyless endpoint published its internal
model_health/model_metadata maps in docs/catalog.json (the only
endpoint carrying them), undocumented beside the model copies that
already state the same evidence; and all 6 active feed deals lacked
the reason key while all 9 expired deals carried it.

Fix: the maps accumulate in state/seen.json (keyless_state, hydrated
before probing and harvested back by main, migrating off a legacy
published catalog on the first sweep), publish strips them from the
catalog and the Router feed, audit_catalog rejects them; every feed
deal carries reason (null while active, a known expiry reason once
expired), repaired at publish and hard-rejected by audit_feed.
"""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, extractor, main as radar_main, publishers, verifier  # noqa: E402

AFF = {"url_params": {}, "sponsored": []}
HEALTH = {"openai-fast": {
    "last_probe_at": 900, "last_probe_outcome": "ok", "http_status": 200,
    "probe_ok": 80, "probe_total": 80, "latency_samples": [240, 260],
    "last_ok_at": 900, "latency_ms": 260, "latency_measured_at": 900}}
METADATA = {"openai-fast": {"supports_tools": True,
                            "supports_vision": False}}


def _endpoint(**over):
    ep = {
        "name": "Pollinations Text", "provider_id": "pollinations",
        "base_url": "https://text.pollinations.ai/openai",
        "check_url": "https://text.pollinations.ai/models",
        "models": ["openai-fast"], "added_at": 100,
        "last_verified": 900,
        "model_health": copy.deepcopy(HEALTH),
        "model_metadata": copy.deepcopy(METADATA),
    }
    ep.update(over)
    return ep


def _catalog():
    return {
        "provider_models": [],
        "keyless_endpoints": [_endpoint()],
        "providers_catalog": [{
            "provider_id": "pollinations", "name": "Pollinations",
            "base_url": "https://text.pollinations.ai/openai",
            "access_section": "truly_free", "requires_key": False,
            "verification_status": "live_probed",
            "last_discovery_at": 900,
            "last_probe_at": 900, "last_probe_outcome": "ok",
            "last_probe_ok_at": 900,
            "models": [{
                "id": "openai-fast", "context_length": 0,
                "supports_tools": True, "supports_vision": False,
                "identity": "unknown", "identity_checked_at": None,
                "last_verified": 900, "probe_ok": 80, "probe_total": 80,
                "latency_ms": 260, "latency_measured_at": 900,
                "latency_samples": [240, 260],
                "last_probe_at": 900, "last_probe_outcome": "ok",
                "added_at": 100,
            }],
        }],
    }


def _deal(**over):
    deal = {
        "key": "acme:credits", "provider": "acme", "model_id": "",
        "category": "llm_api", "deal_type": "credits",
        "routable": False, "openrouter_id": "",
        "context_length": 0, "supports_tools": None,
        "supports_vision": None,
        "claim_url": "https://example.com/claim",
        "direct_url": "https://example.com/claim",
        "has_affiliate": False, "summary": "s", "social_post": "",
        "source": "catalog_credit_offer", "status": "active",
        "added_at": 1798000000, "expired_at": None,
        "valid_until": None, "billing": {}, "tiers": [], "limits": {},
    }
    deal.update(over)
    return deal


class TestKeylessInternalState(unittest.TestCase):
    def _write(self, catalog):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            with mock.patch.object(config, "DOCS_DIR", docs), \
                    mock.patch.object(config, "CATALOG_PATH",
                                      docs / "catalog.json"):
                publishers.write_catalog(catalog, {})
            return json.loads((docs / "catalog.json").read_text())

    def test_publish_strips_internal_maps_keeps_evidence(self):
        out = self._write(_catalog())
        ep = out["keyless_endpoints"][0]
        self.assertNotIn("model_health", ep)
        self.assertNotIn("model_metadata", ep)
        self.assertEqual(ep["status"], "live")
        model = ep["models"][0]
        self.assertEqual((model["probe_ok"], model["probe_total"]),
                         (80, 80))
        self.assertEqual(model["supports_tools"], True)
        self.assertEqual(publishers.audit_catalog(out), [])

    def test_audit_rejects_published_internal_maps(self):
        out = self._write(_catalog())
        out["keyless_endpoints"][0]["model_health"] = HEALTH
        problems = publishers.audit_catalog(out)
        self.assertTrue(any("internal model_health published" in p
                            for p in problems), problems)

    def test_router_feed_strips_internal_maps(self):
        feed = publishers.build_router_feed(_catalog(), AFF)
        ep = feed["keyless_endpoints"][0]
        self.assertNotIn("model_health", ep)
        self.assertNotIn("model_metadata", ep)

    def test_state_round_trip_accumulates_counters(self):
        # Sweep N: state carries 80/80, endpoint published without
        # the maps; hydrate -> probe ok -> harvest must reach 81/81,
        # and a fresh endpoint hydrates the accumulated value.
        state = {"keyless_state": {"Pollinations Text": {
            "model_health": copy.deepcopy(HEALTH),
            "model_metadata": copy.deepcopy(METADATA)}}}
        ep = _endpoint()
        del ep["model_health"], ep["model_metadata"]
        catalog = {"provider_models": [], "keyless_endpoints": [ep]}
        radar_main._hydrate_keyless_state(catalog, state)
        self.assertEqual(
            ep["model_health"]["openai-fast"]["probe_total"], 80)
        get_resp = mock.Mock(status_code=200)
        get_resp.json.return_value = [
            {"name": "openai-fast", "tier": "anonymous",
             "tools": True, "vision": False}]
        post_resp = mock.Mock(status_code=200)
        post_resp.text = "ok"
        with mock.patch.object(verifier.requests, "get",
                               return_value=get_resp), \
                mock.patch.object(verifier.requests, "post",
                                  return_value=post_resp):
            catalog, expired = verifier.reverify_catalog(
                catalog, {"strikes": {}}, None)
        radar_main._harvest_keyless_state(catalog, state, expired)
        saved = state["keyless_state"]["Pollinations Text"]
        self.assertEqual(
            saved["model_health"]["openai-fast"]["probe_ok"], 81)
        self.assertEqual(
            saved["model_health"]["openai-fast"]["probe_total"], 81)
        self.assertEqual(
            saved["model_metadata"]["openai-fast"]["supports_tools"],
            True)
        fresh = _endpoint()
        del fresh["model_health"], fresh["model_metadata"]
        radar_main._hydrate_keyless_state(
            {"keyless_endpoints": [fresh]}, state)
        self.assertEqual(
            fresh["model_health"]["openai-fast"]["probe_total"], 81)

    def test_legacy_published_maps_migrate_into_state(self):
        # First sweep after the fix: the loaded catalog still
        # carries the maps and state is empty; harvest moves them.
        state = {"keyless_state": {}}
        catalog = {"keyless_endpoints": [_endpoint()]}
        radar_main._hydrate_keyless_state(catalog, state)
        radar_main._harvest_keyless_state(catalog, state, [])
        saved = state["keyless_state"]["Pollinations Text"]
        self.assertEqual(
            saved["model_health"]["openai-fast"]["probe_total"], 80)
        self.assertIn("model_metadata", saved)

    def test_expired_endpoint_state_survives(self):
        state = {"keyless_state": {}}
        expired = [_endpoint(status="expired", reason="endpoint_down")]
        radar_main._harvest_keyless_state(
            {"keyless_endpoints": []}, state, expired)
        self.assertEqual(
            state["keyless_state"]["Pollinations Text"]
            ["model_health"]["openai-fast"]["probe_total"], 80)

    def test_load_state_defaults_keyless_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(config, "SEEN_PATH",
                                   Path(tmp) / "seen.json"):
                self.assertEqual(extractor.load_state()["keyless_state"],
                                 {})


class TestFeedReason(unittest.TestCase):
    def test_deal_record_carries_null_reason(self):
        record = publishers._deal_record({
            "provider": "acme", "model_id": "m1",
            "deal_type": "free_tier", "claim_url": "https://example.com",
            "summary": "s"}, AFF)
        self.assertIn("reason", record)
        self.assertIsNone(record["reason"])
        self.assertEqual(record["status"], "active")

    def test_repair_normalizes_reason(self):
        deals = [
            _deal(key="a:credits"),                              # missing
            _deal(key="b:credits", provider="b", reason="stale_45d"),          # stale
            _deal(key="c:credits", status="expired",
                  expired_at=1798000100),                        # missing
            _deal(key="d:credits", status="expired",
                  expired_at=1798000100, reason="promo_ended"),  # kept
            _deal(key="e:credits", status="expired",
                  expired_at=1798000100, reason="bogus"),        # healed
        ]
        publishers._repair_feed_fields(deals)
        self.assertEqual([d["reason"] for d in deals],
                         [None, None, "expired", "promo_ended",
                          "expired"])
        self.assertEqual(publishers.audit_feed(deals), [])

    def test_audit_rejects_reason_shapes(self):
        missing = _deal()
        problems = publishers.audit_feed([missing])
        self.assertTrue(any("missing reason" in p for p in problems),
                        problems)
        active = _deal(reason="stale_45d")
        problems = publishers.audit_feed([active])
        self.assertTrue(any("active with reason" in p
                            for p in problems), problems)
        expired = _deal(status="expired", expired_at=1798000100,
                        reason=None)
        problems = publishers.audit_feed([expired])
        self.assertTrue(any("expired with bad reason" in p
                            for p in problems), problems)

    def test_update_feed_repairs_persisted_deals(self):
        persisted = [
            _deal(key="a:credits"),
            _deal(key="b:credits", status="expired",
                  expired_at=1798000100, reason="repeated_failures"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.json"
            feed_path.write_text(json.dumps(
                {"updated_at": 0, "deals": persisted, "sponsored": []}))
            with mock.patch.object(config, "FEED_PATH", feed_path), \
                    mock.patch.object(config, "DOCS_DIR", Path(tmp)):
                feed = publishers.update_feed([], [], AFF)
        by_key = {d["key"]: d for d in feed["deals"]}
        self.assertIsNone(by_key["a:credits"]["reason"])
        self.assertEqual(by_key["b:credits"]["reason"],
                         "repeated_failures")
        self.assertTrue(all("reason" in d for d in feed["deals"]))


if __name__ == "__main__":
    unittest.main()
