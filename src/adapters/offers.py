"""Offer adapters: card/deposit and credits-only providers.

These SYNC the public (or key-readable) catalog so the portal and
Vibe Router can present them as transparent Offers; end users fund
their own accounts if they choose. Catalog-only offers never send a
chat probe (verification_status stays "catalog_listed", identity
"unknown"). Exception since 2026-12-23: the owner supplied his own
Cerebras and Dahl keys, so those two live-probe with a tiny ping
when a key is configured (keyless_fallback keeps catalog sync when
it is not). Their access_section stays card_or_deposit / credits_only:
a working owner key never re-labels the offer as truly free.
"""
import logging

from .. import config
from .base import (BaseAdapter, ProviderSpec, empty_probe,
                   non_chat_family, payload_shape, stated_non_chat,
                   stated_samples)
from .openai_compat import OpenAICompatAdapter, stated_metadata

log = logging.getLogger(__name__)


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class CatalogOnlyAdapter(BaseAdapter):
    """Base for offer adapters: discovery only, probing is a no-op."""

    def probe(self, model_id: str) -> dict:  # pragma: no cover - never called
        return empty_probe()


class AiHubMixAdapter(CatalogOnlyAdapter):
    """Free subset (-free ids / zero pricing) behind a one-time $1 top-up."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="aihubmix", name="AiHubMix",
            base_url="https://aihubmix.com/v1",
            claim_url="https://aihubmix.com",
            access_section="card_or_deposit",
            requires_key=True,  # calling needs an account key
            keyless_fallback=True,  # public catalog sync only
            probe_mode="catalog_only",
            default_billing={
                "offer_type": "free_tier",
                "requires_deposit": True,
                "deposit_amount_usd": 1,
            },

            default_limits={"limit_basis": "both", "rpm": 10, "rpd": 100, "tpd": 1000000, "reset_window": "daily 00:00 UTC", "limit_source": "reported"},
        )
        super().__init__(spec)

    def discover(self) -> list[dict]:
        status, payload = self.get_json("https://aihubmix.com/api/v1/models", key=None)
        if status != 200:
            log.info("aihubmix: models -> %s", status)
            return []
        rows = payload if isinstance(payload, list) else (
            payload.get("data") if isinstance(payload, dict) else None
        )
        out = []
        for raw in rows or []:
            if not isinstance(raw, dict):
                continue
            mid = raw.get("model_id") or raw.get("id") or raw.get("model")
            if not isinstance(mid, str):
                continue
            pricing = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
            zero = _num(pricing.get("input")) == 0 and _num(pricing.get("output")) == 0
            if not (zero or mid.endswith("-free")):
                continue
            # Stated `types` decides chat-ness: 10 of 48 free rows were
            # decision/video/image_generation/ocr, published as chat
            # (2026-12-19 audit).
            if stated_non_chat(raw) or non_chat_family(mid):
                continue
            out.append(stated_metadata(raw, mid))
        log.info("aihubmix: %d free offer models", len(out))
        return out


class TokenRaAdapter(CatalogOnlyAdapter):
    """Zero-priced rows of the public New-API /api/pricing payload."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="tokenra", name="TokenRa",
            base_url="https://tokenra.io/v1",
            claim_url="https://tokenra.io",
            access_section="card_or_deposit",
            requires_key=True,  # calling needs an account key
            keyless_fallback=True,  # public catalog sync only
            probe_mode="catalog_only",
            default_billing={
                "offer_type": "free_tier",
                "requires_deposit": True,
                "deposit_amount_usd": 10,
            },
        )
        super().__init__(spec)

    def discover(self) -> list[dict]:
        from .wave1 import TokenRouterAdapter
        status, payload = self.get_json("https://tokenra.io/api/pricing", key=None)
        if status != 200:
            log.info("tokenra: pricing -> %s", status)
            return []
        names = TokenRouterAdapter._zero_priced_names(payload)
        out = [{"id": n, "context_length": 0, "supports_tools": None} for n in sorted(names)]
        log.info("tokenra: %d zero-priced offer models", len(out))
        return out


class CerebrasAdapter(OpenAICompatAdapter):
    """Public model list; the trial needs a card to activate.

    Owner key supplied 2026-12-23 (CEREBRAS_API_KEY): live-probe the
    listed models with a tiny ping so the offer carries real health
    evidence. access_section stays card_or_deposit regardless of
    whether the owner's account answers. Without a key,
    keyless_fallback downgrades to catalog sync."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="cerebras", name="Cerebras",
            base_url="https://api.cerebras.ai/v1",
            claim_url="https://cloud.cerebras.ai",
            access_section="card_or_deposit",
            requires_key=True,  # calling needs an account key
            key_env="CEREBRAS_API_KEY",
            keyless_fallback=True,  # public catalog sync when no key
            default_billing={"offer_type": "trial", "requires_card": True},

            default_limits={"limit_basis": "both", "tpd": 1000000, "reset_window": "rolling", "limit_source": "docs"},
        )
        super().__init__(
            spec,
            "https://api.cerebras.ai/public/v1/models",
            "https://api.cerebras.ai/v1/chat/completions",
            lambda raw: True,  # discover() below is authoritative
        )

    def discover(self) -> list[dict]:
        status, payload = self.get_json(
            "https://api.cerebras.ai/public/v1/models", key=None
        )
        if status != 200 or not isinstance(payload, dict):
            log.info("cerebras: public models -> %s", status)
            return []
        out = []
        for raw in payload.get("data") or []:
            if isinstance(raw, dict) and isinstance(raw.get("id"), str):
                out.append(stated_metadata(raw, raw["id"]))
        log.info("cerebras: %d offer models", len(out))
        return out


class DahlAdapter(OpenAICompatAdapter):
    """Signup token pool (credits), public 3-model list.

    Owner key supplied 2026-12-23 (secret DAHLCONSOLE_API_KEY, wired
    as DAHL_API_KEY): live-probe with a tiny ping against the signup
    grant so the credits offer carries real health evidence.
    access_section stays credits_only. Without a key,
    keyless_fallback downgrades to catalog sync."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="dahl", name="Dahl Inference",
            base_url="https://inference.dahl.global/v1",
            claim_url="https://inference.dahl.global",
            access_section="credits_only",
            requires_key=True,  # calling needs an account key
            key_env="DAHL_API_KEY",
            keyless_fallback=True,  # public catalog sync when no key
            default_billing={"offer_type": "free_credits"},

            default_limits={"limit_basis": "tokens", "grant_tokens_total": 100000000, "limit_source": "docs",
                            "limit_note": "one-time signup grant per account pool; expires after 7 idle days; no periodic cap published"},
            default_tiers=[{
                "condition": "Signup token pool (100M tokens, burns after 7 idle days)",
                "credits_usd": None, "rpm": None, "rpd": None, "notes": None,
            }],
        )
        super().__init__(
            spec,
            "https://inference.dahl.global/v1/models",
            "https://inference.dahl.global/v1/chat/completions",
            lambda raw: True,  # discover() below is authoritative
        )

    def discover(self) -> list[dict]:
        status, payload = self.get_json(
            "https://inference.dahl.global/v1/models", key=None
        )
        if status != 200 or not isinstance(payload, dict):
            log.info("dahl: models -> %s", status)
            return []
        out = []
        for raw in payload.get("data") or []:
            if isinstance(raw, dict) and isinstance(raw.get("id"), str):
                out.append(stated_metadata(raw, raw["id"]))
        log.info("dahl: %d offer models", len(out))
        rows = [r for r in payload.get("data") or [] if isinstance(r, dict)]
        if rows:
            log.info("dahl: payload shape %s", ",".join(payload_shape(rows)))
        return out


class SambaNovaOfferAdapter(CatalogOnlyAdapter):
    """Key exists but the account demands a payment method (402 live), so
    the catalog syncs read-only as an Offer. NEVER probes chat."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="sambanova", name="SambaNova Cloud",
            base_url="https://api.sambanova.ai/v1",
            claim_url="https://cloud.sambanova.ai",
            access_section="card_or_deposit",
            key_env="SAMBANOVA_API_KEY",
            probe_mode="catalog_only",
            default_billing={"offer_type": "free_tier", "requires_card": True},

            default_limits={"limit_basis": "both", "rpm": 20, "rpd": 20, "tpd": 200000, "limit_source": "reported"},
        )
        super().__init__(spec)

    def discover(self) -> list[dict]:
        status, payload = self.get_json(
            "https://api.sambanova.ai/v1/models", key=self.key
        )
        if status != 200 or not isinstance(payload, dict):
            log.info("sambanova: models -> %s", status)
            return []
        out = []
        for raw in payload.get("data") or []:
            if isinstance(raw, dict) and isinstance(raw.get("id"), str):
                out.append(stated_metadata(raw, raw["id"]))
        log.info("sambanova: %d offer models", len(out))
        rows = [r for r in payload.get("data") or [] if isinstance(r, dict)]
        if rows:
            log.info("sambanova: payload shape %s", ",".join(payload_shape(rows)))
            log.info("sambanova: stated samples %s",
                     stated_samples(rows, ("sn_metadata", "context_length")))
        return out


class OllamaOfferAdapter(CatalogOnlyAdapter):
    """Key valid but chat is credit-gated (402 live): read-only catalog.
    The edge 1010-blocks the default Python UA — browser UA required."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="ollama", name="Ollama Cloud",
            base_url="https://ollama.com/v1",
            claim_url="https://ollama.com",
            access_section="credits_only",
            key_env="OLLAMA_API_KEY",
            probe_mode="catalog_only",
            user_agent=config.BROWSER_USER_AGENT,
            default_billing={"offer_type": "free_credits"},

            default_limits={"limit_basis": "credits", "concurrency": 3, "limit_source": "docs"},
        )
        super().__init__(spec)

    def discover(self) -> list[dict]:
        status, payload = self.get_json("https://ollama.com/v1/models", key=self.key)
        if status != 200 or not isinstance(payload, dict):
            log.info("ollama: models -> %s", status)
            return []
        out = []
        for raw in payload.get("data") or []:
            if isinstance(raw, dict) and isinstance(raw.get("id"), str):
                out.append(stated_metadata(raw, raw["id"]))
        log.info("ollama: %d offer models", len(out))
        rows = [r for r in payload.get("data") or [] if isinstance(r, dict)]
        if rows:
            log.info("ollama: payload shape %s", ",".join(payload_shape(rows)))
        return out


class BytePlusAdapter(CatalogOnlyAdapter):
    """BytePlus ModelArk: one-time free inference quota per model.

    Docs state 500,000 free tokens per eligible model for new users
    (one-time grant, Free Tokens Only mode pauses instead of billing).
    That is credits, not a recurring free tier: access_section stays
    credits_only. Owner key verified 2026-12-23: keyed /models answers
    200 with 42 rows, but chat pings return 404 ModelNotOpen until the
    owner activates each model service in the console, so this syncs
    the catalog only and never probes. Marker: stated chat/completions
    support + LLM/VLM domain + Published status (image/video/audio/
    embedding rows never publish as chat)."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="byteplus", name="BytePlus ModelArk",
            base_url="https://ark.ap-southeast.bytepluses.com/api/v3",
            claim_url="https://ai.byteplus.com/ark",
            access_section="credits_only",
            requires_key=True,  # calling needs an account key
            key_env="BYTEPLUS_API_KEY",
            probe_mode="catalog_only",
            default_billing={"offer_type": "free_credits"},
            default_limits={
                "limit_basis": "tokens", "grant_tokens_total": 500000,
                "limit_source": "docs",
                "limit_note": "one-time free inference quota per model "
                              "for new users; model service must be "
                              "activated in the console before calling; "
                              "no recurring free tier",
            },
            default_tiers=[{
                "condition": "One-time 500K free tokens per model "
                             "(new users, activation required)",
                "credits_usd": None, "rpm": None, "rpd": None,
                "notes": None,
            }],
        )
        super().__init__(spec)

    def discover(self) -> list[dict]:
        status, payload = self.get_json(
            "https://ark.ap-southeast.bytepluses.com/api/v3/models",
            key=self.key,
        )
        if status != 200 or not isinstance(payload, dict):
            log.info("byteplus: models -> %s", status)
            return []
        out = []
        for raw in payload.get("data") or []:
            if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
                continue
            api = raw.get("api_supported")
            if not (isinstance(api, dict)
                    and api.get("chat/completions") is True):
                continue
            if raw.get("domain") not in ("LLM", "VLM"):
                continue
            if raw.get("status") != "Published":
                continue
            if non_chat_family(raw["id"]):
                continue
            out.append(stated_metadata(raw, raw["id"]))
        log.info("byteplus: %d offer models", len(out))
        return out


class ExperientialLabsAdapter(CatalogOnlyAdapter):
    """Experiential Labs Free core: recurring, but card-gated.

    Pricing/docs state a $0 Free plan with two chat core models
    (GPT-6 Luna, DeepSeek V4.1 Flash) sharing 1M tokens/day at
    10 RPM / 250K TPM per model, after a $1 card verification hold.
    Card required means card_or_deposit, never truly_free. Owner key
    verified 2026-12-23: keyed /v1/models answers 200 (320 rows) and
    the gpt-6-luna ping returns 402 card_required, so this syncs the
    fixed core set only and never probes. Clef is a decision
    endpoint, not chat, and is excluded. Stated context/vision/tools
    refresh from the public catalog slug pages each sweep."""

    FIXED = ("gpt-6-luna", "deepseek-v4.1-flash-1017")

    def __init__(self):
        spec = ProviderSpec(
            provider_id="experientiallabs", name="Experiential Labs",
            base_url="https://api.experientiallabs.ai/v1",
            claim_url="https://www.experientiallabs.ai/pricing",
            access_section="card_or_deposit",
            requires_key=True,  # calling needs an account key + card
            keyless_fallback=True,  # fixed set + public catalog sync
            probe_mode="catalog_only",
            default_billing={"offer_type": "free_tier",
                             "requires_card": True},
            default_limits={
                "limit_basis": "both", "rpm": 10, "tpm": 250000,
                "tpd": 1000000, "reset_window": "daily 00:00 UTC",
                "limit_source": "docs",
                "limit_note": "1M tokens/day shared across core models "
                              "after $1 card verification hold; Free-plan "
                              "stored content joins their data licensing "
                              "program and cannot be disabled",
            },
        )
        super().__init__(spec)

    def discover(self) -> list[dict]:
        out = []
        for slug in self.FIXED:
            model = {"id": slug, "context_length": 0,
                     "supports_tools": None, "supports_vision": None}
            status, payload = self.get_json(
                f"https://api.experientiallabs.ai/api/models/{slug}",
                key=None,
            )
            row = payload.get("model") if isinstance(payload, dict) else None
            if status == 200 and isinstance(row, dict):
                model["upstream_listed"] = True
                ctx = row.get("context_window")
                if isinstance(ctx, int) and ctx > 0:
                    model["context_length"] = ctx
                mods = row.get("input_modalities")
                if isinstance(mods, list):
                    model["supports_vision"] = "image" in mods
                params = row.get("supported_params")
                if isinstance(params, dict) \
                        and isinstance(params.get("tools"), bool):
                    model["supports_tools"] = params["tools"]
            elif status == 404:
                model["upstream_listed"] = False
            out.append(model)
        log.info("experientiallabs: %d offer models", len(out))
        return out
