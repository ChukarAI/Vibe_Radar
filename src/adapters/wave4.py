"""Wave 4 adapters (screenshot checks 2026-12-21): Empero + AI/ML API.

Rules carried over: non-fatal everywhere, keys via parse_api_keys,
identity check on Tier B gateways (suspect = demote + badge, never
auto-delete), stated metadata only. International product wording:
eligibility is per provider terms and the user's own country.
"""
import logging

from .base import ProviderSpec
from .openai_compat import OpenAICompatAdapter

log = logging.getLogger(__name__)

_FREE_BILLING = {"offer_type": "free_tier", "requires_card": False, "requires_deposit": False}


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class EmperoAdapter(OpenAICompatAdapter):
    """Empero (empero.org): public keyless /v1/models verified live
    2026-12-21 (8 rows). Free marker = kind "chat" AND
    pricing_per_million prompt and completion both zero; paid chat rows
    and a $0 speech row exist, so neither half of the marker is enough
    alone. Calling needs a key (keyless chat -> 401 missing_api_key),
    so requires_key stays True and keyless_fallback only syncs the
    public catalog until EMPERO_API_KEY lands; then live probes decide
    (docs quick-start mentions adding credit, but $0 models reserve $0
    worst-case cost, so a zero-balance key plausibly answers; if a
    top-up turns out mandatory the probes will say so and the section
    changes). Docs state 600 requests/min per key, no daily cap.
    Gateway routing to chosen providers -> Tier B identity checks;
    empero/otter-alpha is a stealth model with undisclosed base, so it
    is suspect-prone by design and must never be presented as a named
    base model (demote + badge only, never auto-delete)."""

    @staticmethod
    def _is_free(raw: dict) -> bool:
        if raw.get("kind") != "chat":
            return False
        pricing = raw.get("pricing_per_million")
        if not isinstance(pricing, dict):
            return False
        return (_num(pricing.get("prompt")) == 0
                and _num(pricing.get("completion")) == 0)

    def __init__(self):
        spec = ProviderSpec(
            provider_id="empero", name="Empero",
            base_url="https://api.empero.org/v1",
            claim_url="https://empero.org",
            requires_key=True,  # calling needs a key; keyless_fallback only syncs the public catalog
            key_env="EMPERO_API_KEY",
            keyless_fallback=True,
            default_billing=dict(_FREE_BILLING),
            default_limits={
                "limit_basis": "requests", "rpm": 600,
                "limit_source": "docs",
                "limit_note": "600 requests/min per key default (docs); no daily cap stated",
            },
        )
        super().__init__(
            spec,
            "https://api.empero.org/v1/models",
            "https://api.empero.org/v1/chat/completions",
            self._is_free,
        )


class AimlApiAdapter(OpenAICompatAdapter):
    """AI/ML API (aimlapi.com): fixed promo entry, catalog_only.

    The provider has no free plan; this is a per-model promo. The model
    page states input and output billed at $0 / 1M tokens for
    aimlapi/muse-glimmer-1.5-30b-uncensored (checked 2026-12-21), which
    is why access_section is truly_free, but the public /v1/models
    payload carries no pricing fields, so no price-marker discovery is
    possible and nothing is live-probed yet: catalog_listed until a key
    exists and a probe wave flips this to promo-watch/live. The fixed
    set rides discover_fixed, so upstream_listed stamps delisting from
    the public catalog. The uncensored Qwen4 row on the same landing
    page is priced non-zero on its model page and is deliberately NOT
    included. Served weights are a modified (abliterated) build, so the
    canonical id keeps the -uncensored suffix and never folds into the
    plain muse-glimmer group."""

    FIXED = [
        {"id": "aimlapi/muse-glimmer-1.5-30b-uncensored",
         "context_length": 262144, "supports_tools": None,
         "supports_vision": False},
    ]

    def __init__(self):
        spec = ProviderSpec(
            provider_id="aimlapi", name="AI/ML API",
            base_url="https://api.aimlapi.com/v1",
            claim_url="https://aimlapi.com/models/aimlapi-muse-glimmer-1-5-30b-uncensored",
            requires_key=True,  # calling needs a key; keyless_fallback only syncs the fixed entry
            key_env="AIMLAPI_API_KEY",
            keyless_fallback=True,
            probe_mode="catalog_only",
            default_billing=dict(_FREE_BILLING),
            default_limits={
                "limit_basis": "unknown",
                "limit_source": "reported",
                "limit_note": "per-model $0 promo stated on model page; no per-user cap stated",
            },
        )
        super().__init__(
            spec,
            "https://api.aimlapi.com/v1/models",
            "https://api.aimlapi.com/v1/chat/completions",
            lambda raw: True,
        )

    def discover(self) -> list[dict]:
        return self.discover_fixed(self.FIXED)


class ApmixAdapter(OpenAICompatAdapter):
    """APMix (apmix.ai): one-time free-token grant, credits_only.

    Rejected 2026-12-23 morning (keyed /models answered 200 with zero
    rows, grant terms unstated, substitution reports). Same day the
    provider activated hy4-flash-free on the owner's account and the
    re-probe with the existing key proved it: /v1/models lists exactly
    one row (hy4-flash-free, owned_by hunyuan, context_window 1024000,
    multiplier 0.1, plan free), chat ping 200 with exact echoed model
    and zero credit charged, and a needle inside a 25,285-token prompt
    was retrieved with the exact echo. Docs state every new account
    gets 5M free weighted tokens, no daily limit, no expiry, no card;
    hy4-flash-free counts 0.1x per token, so the grant buys ~50M
    tokens on this model. That is a one-time grant, not a recurring
    free tier: access_section stays credits_only. Marker is the
    provider-stated plan == "free" row field, never the id suffix
    alone, so a paid-plan account listing more models cannot leak
    paid rows into the catalog. Gateway routing -> Tier B identity
    checks stay on (substitution reports are why this was rejected
    first); suspect means demote + badge, never auto-delete. Docs
    state image input and tool calling supported for this model; the
    /models row states neither, so vision stays unstated here and
    tools are measured by the probe instead of claimed."""

    @staticmethod
    def _is_free(raw: dict) -> bool:
        return raw.get("plan") == "free"

    def __init__(self):
        spec = ProviderSpec(
            provider_id="apmix", name="APMix",
            base_url="https://api.apmix.ai/v1",
            claim_url="https://apmix.ai/pricing",
            access_section="credits_only",
            requires_key=True,  # calling needs an account key
            key_env="APMIX_API_KEY",
            default_billing={"offer_type": "free_credits",
                             "requires_card": False,
                             "requires_deposit": False},
            default_limits={
                "limit_basis": "tokens", "grant_tokens_total": 5000000,
                "limit_source": "docs",
                "limit_note": "one-time 5M free weighted tokens per new "
                              "account, no expiry, no card; this model "
                              "counts 0.1x per token (~50M tokens); "
                              "no recurring free tier",
            },
            default_tiers=[{
                "condition": "One-time 5M free weighted tokens "
                             "(new accounts, no card, no expiry)",
                "credits_usd": None, "rpm": None, "rpd": None,
                "notes": None,
            }],
        )
        super().__init__(
            spec,
            "https://api.apmix.ai/v1/models",
            "https://api.apmix.ai/v1/chat/completions",
            self._is_free,
        )
