"""Wave 3 adapters (Round C): Google Gemini free tier as a published
provider.

Rules carried over from Waves 1-2: non-fatal everywhere, keys via
parse_api_keys, per-provider silent baselines + drain caps, identity
check on Tier B gateways. Gemini is Tier A (first-party Google), so a
passing probe verifies it.

Design notes (Mohmmad-approved 2026-12-11):
- Gemini's free model lineup is STABLE for months — it does not rotate
  like promo providers — so a FIXED set (Z.ai pattern) is correct, and
  ONE shared key is fine: the adapter reuses GEMINI_API_KEY, the same
  key the extractor already uses. No separate provider key.
- The shared key's free-tier budget (~10 RPM / ~1,500 RPD, per-project,
  community-tracked — Google no longer publishes per-model limits
  centrally, hence limit_source "reported") is shared with extraction,
  so the adapter is canary-capped: at most 2 lightweight probes per
  24h; the whole fixed catalog rides on a healthy canary (Cloudflare
  pattern in src/multi.py).
- Free set verified against Google's own models page
  (ai.google.dev/gemini-api/docs/models, 2026-12-11): gemini-4-hydrogen,
  gemini-3.8-flash, gemini-3.6-flash, gemini-3.5-flash-lite,
  gemini-3.1-flash-lite, all 1M context. Gemma 4 is listed as free on
  the pricing page but its exact API model IDs are not on the models
  page, so it is deliberately NOT in the fixed set (a wrong ID would
  be probed and fail); add it only with a verified ID.
- OpenAI-compatible base: generativelanguage.googleapis.com/v1beta/openai/
  (verified against Google's docs + independent trackers, 2026-12-11).
"""
import logging

from .base import ProviderSpec
from .openai_compat import OpenAICompatAdapter

log = logging.getLogger(__name__)

_FREE_BILLING = {"offer_type": "free_tier", "requires_card": False, "requires_deposit": False}


class GeminiAdapter(OpenAICompatAdapter):
    """Fixed $0 set (verified 2026-12-11). Canary-capped because the key
    is shared with the extractor."""

    FIXED = [
        {"id": "gemini-4-hydrogen", "context_length": 1048576, "supports_tools": None},
        {"id": "gemini-3.8-flash", "context_length": 1048576, "supports_tools": None},
        {"id": "gemini-3.6-flash", "context_length": 1048576, "supports_tools": None},
        {"id": "gemini-3.5-flash-lite", "context_length": 1048576, "supports_tools": None},
        {"id": "gemini-3.1-flash-lite", "context_length": 1048576, "supports_tools": None},
    ]

    def __init__(self):
        spec = ProviderSpec(
            provider_id="gemini", name="Google Gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            claim_url="https://aistudio.google.com",
            key_env="GEMINI_API_KEY",
            probe_mode="canary",
            canary_limit=2,
            default_billing=dict(_FREE_BILLING),
            # Numeric free limits are not published in docs (signed-in
            # AI Studio only); nulls are the honest value.
            default_limits={
                "limit_basis": "both",
                "reset_window": "daily 00:00 Pacific",
                "limit_source": "reported",
            },
        )
        super().__init__(
            spec,
            "https://generativelanguage.googleapis.com/v1beta/openai/v1/models",
            "https://generativelanguage.googleapis.com/v1beta/openai/v1/chat/completions",
            lambda raw: True,
        )

    def discover(self) -> list[dict]:
        return [dict(m) for m in self.FIXED]
