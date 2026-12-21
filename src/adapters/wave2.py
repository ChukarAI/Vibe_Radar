"""Wave 2 adapters (Round B): the next eight truly-free sources + the
B.AI rotating-promo watch.

Rules carried over from Wave 1: non-fatal everywhere, keys via
parse_api_keys, per-provider silent baselines + drain caps, identity
check on Tier B gateways. BazaarLink / Cline / Atria downgrade to
catalog_only while their key is unset so zero-spend discovery already
runs today.
"""
import logging

from .. import config
from .base import BaseAdapter, ProviderSpec, empty_probe
from .openai_compat import (OpenAICompatAdapter, payload_outcome,
                            probe_failure_detail)

log = logging.getLogger(__name__)

_FREE_BILLING = {"offer_type": "free_tier", "requires_card": False, "requires_deposit": False}


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _zero_price_fields(raw: dict, *keys) -> bool:
    """True when at least one of the given price fields exists and all
    present ones are zero (prices may be numbers or numeric strings)."""
    values = [raw.get(k) for k in keys if raw.get(k) is not None]
    if not values:
        return False
    return all(_num(v) == 0 for v in values)


class NovitaAdapter(OpenAICompatAdapter):
    """Free marker = per-million prices (input_token_price_per_m /
    output_token_price_per_m) == 0. Verified live 2026-12-02: the
    account's catalog currently holds NO zero-priced models, so the
    adapter legitimately publishes nothing until a promo rotates in."""

    @staticmethod
    def _zero_per_m(raw: dict) -> bool:
        return _zero_price_fields(
            raw, "input_token_price_per_m", "output_token_price_per_m"
        )

    def __init__(self):
        spec = ProviderSpec(
            provider_id="novita", name="Novita AI",
            base_url="https://api.novita.ai/openai/v1",
            claim_url="https://novita.ai",
            key_env="NOVITA_API_KEY",
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "both", "rpm": 30, "tpm": 50000000, "limit_source": "reported"},
        )
        super().__init__(
            spec,
            "https://api.novita.ai/openai/v1/models",
            "https://api.novita.ai/openai/v1/chat/completions",
            self._zero_per_m,
        )


class BazaarLinkAdapter(OpenAICompatAdapter):
    """Keyless /v1/models (139 models probed live in round 3). Free
    marker: pricing.prompt/completion == "0" (string) and/or :free.
    Keyless -> catalog_only; keyed -> live probes."""

    @staticmethod
    def _is_free(raw: dict) -> bool:
        mid = raw.get("id")
        if isinstance(mid, str) and mid.endswith(":free"):
            return True
        pricing = raw.get("pricing")
        if isinstance(pricing, dict):
            return _zero_price_fields(pricing, "prompt", "completion")
        return False

    def __init__(self):
        spec = ProviderSpec(
            provider_id="bazaarlink", name="BazaarLink",
            base_url="https://api.bazaarlink.ai/v1",
            claim_url="https://bazaarlink.ai",
            requires_key=True,  # calling needs a key; keyless_fallback only syncs the public catalog
            key_env="BAZAARLINK_API_KEY",
            keyless_fallback=True,
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "both", "rpm": 10, "rpd": 60, "concurrency": 2, "reset_window": "daily 00:00 UTC", "limit_source": "docs"},
        )
        super().__init__(
            spec,
            "https://api.bazaarlink.ai/v1/models",
            "https://api.bazaarlink.ai/v1/chat/completions",
            self._is_free,
        )


class KenariAdapter(OpenAICompatAdapter):
    """Kenari (kenari.id, Indonesia): public no-key /v1/models verified
    live 2026-12-18; free marker pricing.free == true (ids end :free).
    Free tier 5 RPM / 50 RPD from public pricing endpoint. Keyless ->
    catalog sync; keyed -> live probes."""

    @staticmethod
    def _is_free(raw: dict) -> bool:
        pricing = raw.get("pricing")
        if isinstance(pricing, dict) and pricing.get("free") is True:
            return True
        mid = raw.get("id")
        return isinstance(mid, str) and mid.endswith(":free")

    def __init__(self):
        spec = ProviderSpec(
            provider_id="kenari", name="Kenari",
            base_url="https://kenari.id/v1",
            claim_url="https://kenari.id",
            requires_key=True,
            key_env="KENARI_API_KEY",
            keyless_fallback=True,
            default_billing=dict(_FREE_BILLING),
            default_limits={"limit_basis": "requests", "rpm": 5, "rpd": 50,
                            "reset_window": "daily", "limit_source": "docs"},
        )
        super().__init__(
            spec,
            "https://kenari.id/v1/models",
            "https://kenari.id/v1/chat/completions",
            self._is_free,
        )


class ClineAdapter(OpenAICompatAdapter):
    """Main public models feed ONLY — the recommended-models feed
    currently carries NO free tags (round-3 correction). Free marker:
    $0 `:free` rows / zero prices in the main feed. Keyless feed sync
    when the key is unset; live probes when it is set."""

    FEED_URL = "https://api.cline.bot/api/v1/ai/cline/models"

    @staticmethod
    def _is_free(raw: dict) -> bool:
        mid = raw.get("id") or raw.get("model_id") or raw.get("model")
        if isinstance(mid, str) and mid.endswith(":free"):
            return True
        pricing = raw.get("pricing")
        if isinstance(pricing, dict) and _zero_price_fields(
            pricing, "prompt", "completion", "input", "output",
            "input_price", "output_price",
        ):
            return True
        return _zero_price_fields(
            raw, "price", "input_price", "output_price",
        )

    def __init__(self):
        spec = ProviderSpec(
            provider_id="cline", name="Cline",
            access_section="credits_only",  # free usage is IDE/CLI only, not via API
            base_url="https://api.cline.bot/api/v1",
            claim_url="https://docs.cline.bot/api/overview",
            requires_key=True,  # calling needs a key; keyless_fallback only syncs the public catalog
            key_env="CLINE_API_KEY",
            keyless_fallback=True,
            # Docs 2026-12-16: free-model promos are IDE/CLI only and
            # explicitly not supported through the API; API use is
            # pay-as-you-go credits. Publishing free_tier/no-card/
            # no-deposit here told Router and the portal filters the
            # opposite of access_section (live audit 2026-12-21).
            # Card/deposit for buying credits is unpublished: null.
            default_billing={"offer_type": "free_credits"},
        )
        super().__init__(
            spec,
            self.FEED_URL,
            "https://api.cline.bot/api/v1/chat/completions",
            self._is_free,
        )

    def fetch_models_payload(self):
        """The feed is a public catalog list, not a plain OpenAI /models
        response: accept list or {data: [...]} / {models: [...]}."""
        status, payload = self.get_json(self.FEED_URL, key=None)
        if status != 200:
            log.info("cline: models feed -> %s", status)
            return []
        if isinstance(payload, list):
            rows = payload
        elif isinstance(payload, dict):
            rows = payload.get("data") or payload.get("models") or []
        else:
            rows = []
        return [m for m in rows if isinstance(m, dict)]


class AirforceAdapter(OpenAICompatAdapter):
    """1 RPM free tier: max 2 new probes per sweep, 61s pacing, 48h
    reverify. The /models list is public (verified keyless 2026-12-18:
    673 rows); the free marker is NOT a zero price (price fields carry
    the official per-million price even on free rows, so the old
    zero-price marker matched 0) — it is access_tiers containing "free"
    on a chat model the provider does not itself report down /
    major_outage. tier == "free" alone is not enough: two rows carried
    it with access_tiers ["paid_only"]. Keyless -> catalog sync;
    keyed -> live probes."""

    @staticmethod
    def _is_free(raw: dict) -> bool:
        if raw.get("supports_chat") is not True:
            return False
        if raw.get("status") in ("down", "major_outage"):
            return False
        access = raw.get("access_tiers")
        if isinstance(access, list):
            return "free" in access
        return raw.get("tier") == "free"

    def __init__(self):
        spec = ProviderSpec(
            provider_id="airforce", name="Api.Airforce",
            base_url="https://api.airforce/v1",
            claim_url="https://api.airforce",
            requires_key=True,  # calling needs a key; keyless_fallback only syncs the public catalog
            key_env="AIRFORCE_API_KEY",
            keyless_fallback=True,
            max_new_probes_per_run=2,
            probe_pacing_secs=61,
            reverify_interval_secs=172800,
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "requests", "rpm": 1, "rpd": 1000, "reset_window": "daily", "limit_source": "docs"},
        )
        super().__init__(
            spec,
            "https://api.airforce/v1/models",
            "https://api.airforce/v1/chat/completions",
            self._is_free,
        )


class AgnesAdapter(OpenAICompatAdapter):
    """$0 Flash set. The /models price field was unverified in research,
    so the marker accepts a zero price when present — and, when a model
    carries no price fields at all, the documented Flash ids (the
    provider's own $0 "Angel User Trial" set). The live probe is what
    ultimately proves a model free."""

    @staticmethod
    def _is_free(raw: dict) -> bool:
        mid = raw.get("id")
        if not isinstance(mid, str):
            return False
        price_fields = [raw.get(k) for k in ("price", "input_price", "output_price")]
        pricing = raw.get("pricing")
        if isinstance(pricing, dict):
            price_fields += [pricing.get(k) for k in
                             ("prompt", "completion", "input", "output",
                              "input_price", "output_price")]
        present = [v for v in price_fields if v is not None]
        if present:
            return all(_num(v) == 0 for v in present)
        return "flash" in mid.lower()

    def __init__(self):
        spec = ProviderSpec(
            provider_id="agnes", name="Agnes AI",
            base_url="https://apihub.agnes-ai.com/v1",
            claim_url="https://agnes-ai.com",
            key_env="AGNES_API_KEY",
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "requests", "rpm": 20, "limit_source": "docs"},
        )
        super().__init__(
            spec,
            "https://apihub.agnes-ai.com/v1/models",
            "https://apihub.agnes-ai.com/v1/chat/completions",
            self._is_free,
        )


class SiliconFlowAdapter(OpenAICompatAdapter):
    """Zero-priced models in the keyed catalog (price == 0, or zero
    input/output prices)."""

    @staticmethod
    def _is_free(raw: dict) -> bool:
        if _zero_price_fields(raw, "price", "input_price", "output_price"):
            return True
        pricing = raw.get("pricing")
        return isinstance(pricing, dict) and _zero_price_fields(
            pricing, "prompt", "completion", "input", "output",
            "input_price", "output_price",
        )

    def __init__(self):
        spec = ProviderSpec(
            provider_id="siliconflow", name="SiliconFlow",
            base_url="https://api.siliconflow.com/v1",
            claim_url="https://siliconflow.cn",
            key_env="SILICONFLOW_API_KEY",
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "both", "limit_source": "docs"},
        )
        super().__init__(
            spec,
            "https://api.siliconflow.com/v1/models",
            "https://api.siliconflow.com/v1/chat/completions",
            self._is_free,
        )


class NaraRouterAdapter(OpenAICompatAdapter):
    """Free marker = -free suffix OR both IDR prices zero. Live-verified
    2026-12-17: /v1/models returns the whole 40-model catalog (not just
    the free set, contrary to the original entitlement assumption);
    paid ids answer 402 and some -free ids are top-up-tier gated (403)
    — the probe classifies those dead per-model. The both-zero arm was
    added 2026-12-21 for the mistral-5-0-nano promo (20B-token shared
    pool, redeem-code activation): it is the only both-zero row (a few
    rows price output 0 with paid input, so both fields must be present
    and zero), it self-expires if a price returns when the pool ends,
    and a probe before redeem answers 402 payment_required, which
    payload_outcome classifies dead per-model (unpublished, dead-memory
    48h, no provider auth-hold). The redeem-code string itself is not
    a model id (chat probe 404 not_found, absent from /models,
    2026-12-21); mistral-5-0-nano is the answering id once the account
    redeem takes effect. Documented plan facts attach to every model,
    promo grant terms ride model_limits for the nano id."""

    @staticmethod
    def _is_free(raw: dict) -> bool:
        mid = raw.get("id")
        if isinstance(mid, str) and mid.endswith("-free"):
            return True
        return (_num(raw.get("input_idr_per_1m")) == 0
                and _num(raw.get("output_idr_per_1m")) == 0)

    def __init__(self):
        spec = ProviderSpec(
            provider_id="nararouter", name="NaraRouter",
            base_url="https://router.bynara.id/v1",
            claim_url="https://bynara.id",
            key_env="NARAROUTER_API_KEY",
            default_billing={
                "offer_type": "free_tier",
                "requires_card": False,
                "requires_deposit": False,
            },
            default_limits={
                "limit_basis": "both",
                "rpm": 30,
                "tpd": 3000000,
                "concurrency": 2,
                "reset_window": "daily",
                "limit_source": "docs",
            },
            model_limits={
                # Promo terms from the provider announcement
                # (2026-12-21): 150M tokens/user cap drawn from a 20B
                # shared pool, first 1,000 users, ends when the pool
                # is exhausted. Numeric rpm/rpd for the promo model
                # are unpublished, so they stay null.
                "mistral-5-0-nano": {
                    "limit_basis": "tokens",
                    "grant_tokens_total": 150000000,
                    "limit_source": "reported",
                    "limit_note": "promo: 150M tokens/user cap, 20B shared pool, first 1000 users; ends when pool exhausted",
                },
            },
        )
        super().__init__(
            spec,
            "https://router.bynara.id/v1/models",
            "https://router.bynara.id/v1/chat/completions",
            self._is_free,
        )


class AtriaAdapter(OpenAICompatAdapter):
    """Fixed entry: Atria Dawn has no discovery feed (single model,
    free research preview). Live probe when the key is set; without a
    key it is emitted as a catalog_listed fixed entry."""

    FIXED = {"id": "Atria-Dawn", "context_length": 524288, "supports_tools": None}

    def __init__(self):
        spec = ProviderSpec(
            provider_id="atria", name="Atria Dawn",
            base_url="https://api.atria-asi.ai/v1",
            claim_url="https://api.atria-asi.ai/docs",
            requires_key=True,  # calling needs a key; keyless_fallback only syncs the public catalog
            key_env="ATRIA_API_KEY",
            keyless_fallback=True,
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "tokens", "grant_tokens_total": 100000000, "limit_source": "reported",
                            "limit_note": "reported one-time grant per account; official numeric limits unpublished"},
        )
        super().__init__(
            spec,
            "https://api.atria-asi.ai/v1/models",
            "https://api.atria-asi.ai/v1/chat/completions",
            lambda raw: True,
        )

    def discover(self) -> list[dict]:
        return self.discover_fixed([self.FIXED])


class BaiPromoWatchAdapter(OpenAICompatAdapter):
    """B.AI rotating-promo watch. Balance is 0; a 400
    `insufficient_user_quota` is NOT auth and NOT dead — it means this
    model is not free RIGHT NOW (outcome "not_free"), silently skipped
    with zero strikes. An HTTP 200 probe means the promo is live."""

    PROMO_SLICE = 4

    def __init__(self):
        spec = ProviderSpec(
            provider_id="bai", name="B.AI (Bank of AI)",
            base_url="https://api.b.ai/v1",
            claim_url="https://b.ai",
            key_env="BAI_API_KEY",
            probe_mode="promo_watch",
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "credits", "limit_source": "reported"},
        )
        super().__init__(
            spec,
            "https://api.b.ai/v1/models",
            "https://api.b.ai/v1/chat/completions",
            lambda raw: isinstance(raw.get("id"), str),
        )

    def probe(self, model_id: str) -> dict:
        result = empty_probe()
        self._pace()
        status, payload, latency, headers = self.post_chat(
            self.chat_url,
            self.key,
            {
                "model": model_id,
                "max_tokens": 5,
                "messages": [{"role": "user", "content": "ping"}],
            },
            timeout=config.PROBE_TIMEOUT,
        )
        result["latency_ms"] = latency
        if status == 400 and isinstance(payload, dict):
            body = str(payload.get("message", "") or payload.get("error", ""))
            if "insufficient_user_quota" in body.lower():
                result["outcome"] = "not_free"
                return result
        outcome = payload_outcome(status, payload)
        result["outcome"] = outcome
        if outcome != "ok":
            result["detail"] = probe_failure_detail(status, payload)
            log.info("%s: probe %s -> %s (%s)", self.spec.provider_id,
                     model_id, outcome, result["detail"])
        if outcome != "ok" or not isinstance(payload, dict):
            return result
        echoed = payload.get("model")
        result["echoed_model"] = echoed if isinstance(echoed, str) else None
        usage = payload.get("usage")
        if isinstance(usage, dict):
            tokens = usage.get("prompt_tokens")
            result["prompt_tokens"] = tokens if isinstance(tokens, int) else None
        return result


def _orca_free_marker(raw: dict) -> bool:
    """OrcaRouter free marker (docs.orcarouter.ai/routing/free-models):
    a pricing block with a single zero per-request entry and no per-token
    prices. Verified live 2026-12-17: exactly the two -free models match;
    per-request paid media models carry a non-zero request price."""
    pricing = raw.get("pricing")
    if not isinstance(pricing, dict):
        return False
    if "prompt" in pricing or "completion" in pricing:
        return False
    return _num(pricing.get("request")) == 0


class OrcaRouterAdapter(OpenAICompatAdapter):
    """Live free tier (promoted from catalog-only offer 2026-12-17).

    No card/deposit: a never-paid account gets 10 RPM / 50 RPD on -free
    models plus an unpublished per-request prompt cap, gated on linking
    an established GitHub account (or topping up). Probe budget stays
    small against the 50/day allowance. Context length is not published
    in /v1/models, so it stays 0 (unknown) — which also keeps the
    identity needle test (and its prompt-cap 400) out of the way.
    The /models list itself is public (verified keyless 2026-12-18:
    216 rows, the two -free rows match the marker), so without a key
    the adapter catalog-syncs instead of being skipped with a stale
    carried entry; a key switches it to live probes.
    """

    def __init__(self):
        spec = ProviderSpec(
            provider_id="orcarouter", name="OrcaRouter",
            base_url="https://api.orcarouter.ai/v1",
            claim_url="https://orcarouter.ai",
            requires_key=True,  # calling needs a key; keyless_fallback only syncs the public catalog
            key_env="ORCAROUTER_API_KEY",
            keyless_fallback=True,
            max_new_probes_per_run=4,
            default_billing=dict(_FREE_BILLING),
            default_limits={
                "limit_basis": "requests",
                "rpm": 10,
                "rpd": 50,
                "limit_source": "docs",
            },
        )
        super().__init__(
            spec,
            "https://api.orcarouter.ai/v1/models",
            "https://api.orcarouter.ai/v1/chat/completions",
            _orca_free_marker,
        )
