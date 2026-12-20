"""Zero-spend Offer adapters (probe_mode = catalog_only).

Mohmmad will NOT fund or add a card to card/deposit providers. These
adapters only SYNC the public (or key-readable) catalog so the portal and
Vibe Router can present them as transparent Offers — end users fund their
own accounts if they choose. They NEVER send a chat probe:
verification_status stays "catalog_listed" and identity stays "unknown".
"""
import logging

from .. import config
from .base import (BaseAdapter, ProviderSpec, empty_probe,
                   non_chat_family, payload_shape, stated_non_chat,
                   stated_samples)
from .openai_compat import stated_metadata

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


class CerebrasAdapter(CatalogOnlyAdapter):
    """Public model list; the trial needs a card to activate."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="cerebras", name="Cerebras",
            base_url="https://api.cerebras.ai/v1",
            claim_url="https://cloud.cerebras.ai",
            access_section="card_or_deposit",
            requires_key=True,  # calling needs an account key
            keyless_fallback=True,  # public catalog sync only
            probe_mode="catalog_only",
            default_billing={"offer_type": "trial", "requires_card": True},

            default_limits={"limit_basis": "both", "tpd": 1000000, "reset_window": "rolling", "limit_source": "docs"},
        )
        super().__init__(spec)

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


class DahlAdapter(CatalogOnlyAdapter):
    """Signup token pool (credits), public 3-model list."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="dahl", name="Dahl Inference",
            base_url="https://inference.dahl.global/v1",
            claim_url="https://inference.dahl.global",
            access_section="credits_only",
            requires_key=True,  # calling needs an account key
            keyless_fallback=True,  # public catalog sync only
            probe_mode="catalog_only",
            default_billing={"offer_type": "free_credits"},

            default_limits={"limit_basis": "tokens", "grant_tokens_total": 100000000, "limit_source": "docs",
                            "limit_note": "one-time signup grant per account pool; expires after 7 idle days; no periodic cap published"},
            default_tiers=[{
                "condition": "Signup token pool (100M tokens, burns after 7 idle days)",
                "credits_usd": None, "rpm": None, "rpd": None, "notes": None,
            }],
        )
        super().__init__(spec)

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
