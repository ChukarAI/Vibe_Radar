"""Wave 1 adapters: every already-healthy or keyless source.

Each adapter skips cleanly when its key is unset (configured() == False).
Free-marker logic per provider comes from the live research + health
checks of 2026-12-01/02 — see the Neon briefing doc.
"""
import logging

from .. import config
from .base import (BaseAdapter, ProviderSpec, empty_probe,
                   non_chat_family, payload_shape, stated_non_chat)
from .openai_compat import (OpenAICompatAdapter, payload_outcome,
                            probe_failure_detail)

log = logging.getLogger(__name__)

_FREE_BILLING = {"offer_type": "free_tier", "requires_card": False, "requires_deposit": False}


def _suffix_free(raw: dict) -> bool:
    mid = raw.get("id")
    return isinstance(mid, str) and mid.endswith(":free")


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class TokenHarborAdapter(OpenAICompatAdapter):
    def __init__(self):
        spec = ProviderSpec(
            provider_id="tokenharbor", name="Token Harbor",
            base_url="https://tokenharbor.ai/v1",
            claim_url="https://tokenharbor.ai",
            key_env="TOKENHARBOR_API_KEY",
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "credits", "rpm": 60, "rph": 1800, "reset_window": "rolling 7d", "limit_source": "docs",
                            "limit_note": "rate caps per account (100 rpm / 3000 per hour per IP); free allowance is a rolling 7d value pool, amount unpublished"},
        )
        super().__init__(
            spec,
            "https://tokenharbor.ai/v1/models",
            "https://tokenharbor.ai/v1/chat/completions",
            _suffix_free,
        )


class RequestyAdapter(OpenAICompatAdapter):
    """Free marker = TOP-LEVEL input_price/output_price == 0 (floats).

    Verified live 2026-12-02: the prices are NOT in a nested pricing
    object on this router.
    """

    @staticmethod
    def _zero_price(raw: dict) -> bool:
        return _num(raw.get("input_price")) == 0 and _num(raw.get("output_price")) == 0

    def __init__(self):
        spec = ProviderSpec(
            provider_id="requesty", name="Requesty",
            base_url="https://router.requesty.ai/v1",
            claim_url="https://requesty.ai",
            key_env="REQUESTY_API_KEY",
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "requests", "rpm": 20, "rpd": 200, "reset_window": "daily", "limit_source": "docs"},
        )
        super().__init__(
            spec,
            "https://router.requesty.ai/v1/models",
            "https://router.requesty.ai/v1/chat/completions",
            self._zero_price,
        )


class TokenRouterAdapter(OpenAICompatAdapter):
    """Free set = zero-priced rows of the PUBLIC /api/pricing payload
    (New-API shape), cross-matched against the keyed /models list; ids
    carrying a :free / -free marker in /models also count."""

    PRICING_URL = "https://api.tokenrouter.com/api/pricing"

    @staticmethod
    def _zero_priced_names(payload) -> set:
        """New-API pricing semantics (verified against live payloads):
        quota_type 1 = pay-per-call -> free iff model_price == 0;
        quota_type 0 = token-billed -> model_price is a placeholder and
        free iff model_ratio == 0. Without quota_type, require both 0."""
        names = set()
        rows = []
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, list):
                rows = data
            elif isinstance(data, dict):
                rows = [v for v in data.values() if isinstance(v, dict)]
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = row.get("model_name") or row.get("model") or row.get("name")
            if not isinstance(name, str):
                continue
            price = _num(row.get("model_price"))
            ratio = _num(row.get("model_ratio"))
            quota_type = row.get("quota_type")
            if quota_type == 1:
                free = price == 0
            elif quota_type == 0:
                free = ratio == 0
            else:
                free = price == 0 and ratio == 0
            if free:
                names.add(name)
        return names

    def __init__(self):
        spec = ProviderSpec(
            provider_id="tokenrouter", name="TokenRouter",
            base_url="https://api.tokenrouter.com/v1",
            claim_url="https://tokenrouter.com",
            key_env="TOKENROUTER_API_KEY",
            default_billing=dict(_FREE_BILLING),
        )
        super().__init__(
            spec,
            "https://api.tokenrouter.com/v1/models",
            "https://api.tokenrouter.com/v1/chat/completions",
            _suffix_free,
        )

    def discover(self) -> list[dict]:
        # Auxiliary: the public pricing page answering must not count
        # as discovery success while /models 401s on a dead key.
        _status, payload = self.get_json(self.PRICING_URL, key=None,
                                         counts_for_discovery=False)
        zero_names = self._zero_priced_names(payload)
        out = []
        marked = []
        rows = self.fetch_models_payload()
        for raw in rows:
            mid = raw.get("id")
            if not isinstance(mid, str):
                continue
            base_name = mid.split("/")[-1]
            if stated_non_chat(raw) or non_chat_family(mid):
                continue
            if (
                mid.endswith(":free") or mid.endswith("-free")
                or mid in zero_names or base_name in zero_names
            ):
                marked.append(raw)
                model = self.normalize_model(raw)
                if model:
                    out.append(model)
        log.info("tokenrouter: %d free models discovered of %d rows",
                 len(out), len(rows))
        self._log_payload_shape(marked or rows)
        return out


class GroqAdapter(OpenAICompatAdapter):
    """The account's /models list IS the free-plan set. The edge is behind
    Cloudflare bot rules: BROWSER_USER_AGENT is mandatory (1010 otherwise).
    Speech models (Whisper STT, Orpheus/PlayAI TTS) are not chat models
    and are filtered out — they can never pass a chat probe.
    """

    _SKIP = ("whisper", "orpheus", "playai-tts", "-tts", "text-to-speech",
             "prompt-guard", "safeguard")

    def _is_chat(self, raw: dict) -> bool:
        mid = raw.get("id")
        return isinstance(mid, str) and not any(m in mid.lower() for m in self._SKIP)

    def __init__(self):
        spec = ProviderSpec(
            provider_id="groq", name="Groq",
            base_url="https://api.groq.com/openai/v1",
            claim_url="https://console.groq.com",
            key_env="GROQ_API_KEY",
            user_agent=config.BROWSER_USER_AGENT,
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "both", "rpm": 10, "rpd": 100, "tpm": 8000, "tpd": 200000, "reset_window": "daily 00:00 UTC", "limit_source": "docs"},
        )
        super().__init__(
            spec,
            "https://api.groq.com/openai/v1/models",
            "https://api.groq.com/openai/v1/chat/completions",
            self._is_chat,
        )


def _cloudflare_stated(item: dict) -> dict:
    """Stated metadata from a Workers AI models/search item.

    The catalog item carries a properties list of {property_id, value}
    pairs (values often strings). Only stated values are read —
    context_window, function_calling, vision; anything absent or in an
    unrecognised shape stays 0/None, never guessed from the model name.
    """
    props = {}
    raw_props = item.get("properties")
    if isinstance(raw_props, list):
        for prop in raw_props:
            if isinstance(prop, dict) and isinstance(prop.get("property_id"), str):
                props[prop["property_id"]] = prop.get("value")
    elif isinstance(raw_props, dict):
        props = raw_props

    def _bool(value):
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        return None

    try:
        context = int(str(props.get("context_window")).replace(",", ""))
    except (TypeError, ValueError):
        context = 0
    return {
        "context_length": context if context > 0 else 0,
        "supports_tools": _bool(props.get("function_calling")),
        "supports_vision": _bool(props.get("vision")),
    }


def _cloudflare_task(item: dict) -> str | None:
    """Stated Workers AI task name (e.g. "Text Generation"), or None
    when the catalog item does not state one."""
    task = item.get("task")
    if isinstance(task, dict) and isinstance(task.get("name"), str):
        return task["name"]
    return None


def _cloudflare_requires_paid(item: dict) -> bool:
    """True only when the item states require_workers_paid — such a
    model is not free-tier usable and must not publish as free."""
    raw_props = item.get("properties")
    if isinstance(raw_props, list):
        for prop in raw_props:
            if isinstance(prop, dict) and prop.get(
                    "property_id") == "require_workers_paid":
                value = prop.get("value")
                return value is True or (
                    isinstance(value, str)
                    and value.strip().lower() == "true")
    elif isinstance(raw_props, dict):
        value = raw_props.get("require_workers_paid")
        return value is True or (
            isinstance(value, str) and value.strip().lower() == "true")
    return False


class CloudflareAdapter(BaseAdapter):
    """Workers AI: full catalog discovery, canary probing only.

    The free plan budget is 10k neurons/day for the WHOLE account, so we
    never probe per model: at most `canary_limit` lightweight models per
    24h confirm plan health, and the discovered catalog rides on that.
    """

    def __init__(self):
        spec = ProviderSpec(
            provider_id="cloudflare", name="Cloudflare Workers AI",
            base_url="https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1",
            claim_url="https://developers.cloudflare.com/workers-ai/",
            key_env="CLOUDFLARE_API_TOKEN",
            extra_env=("CLOUDFLARE_ACCOUNT_ID",),
            probe_mode="canary",
            canary_limit=2,
            wire_format="cloudflare_workers_ai",
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "credits", "rpm": 300, "reset_window": "daily 00:00 UTC", "limit_source": "docs"},
        )
        super().__init__(spec)

    @property
    def _account(self) -> str:
        return self.extras.get("CLOUDFLARE_ACCOUNT_ID", "")

    def _api(self, path: str) -> str:
        return f"https://api.cloudflare.com/client/v4/accounts/{self._account}{path}"

    _SKIP = ("embed", "rerank", "whisper", "image", "tts", "asr", "translat",
             "classif", "summar", "detect", "upscal", "segment", "depth",
             "pose", "ocr", "bart", "clip", "resnet", "uform", "melotts",
             "aura", "flux", "dreamshaper", "stable-diffusion", "phoenix",
             # Guard classifiers state task "Text Generation" yet are
             # not chat (llama-guard-3-8b published, 2026-12-19 audit).
             "guard", "safeguard")

    def discover(self) -> list[dict]:
        status, payload = self.get_json(
            self._api("/ai/models/search?per_page=100"), key=self.key
        )
        if status != 200 or not isinstance(payload, dict) or payload.get("success") is not True:
            log.info("cloudflare: models/search -> %s", status)
            return []
        out = []
        dropped_tasks: dict[str, int] = {}
        dropped_paid = 0
        for item in payload.get("result") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not isinstance(name, str) or not name.startswith("@cf/"):
                continue
            # The stated task decides chat-ness when present: the name
            # filter alone published embedding (bge-*), STT (nova-3),
            # translation (indictrans2/m2m100) and guard models as chat
            # (2026-12-19 audit, 38 published). Name filter stays as
            # the fallback for items stating no task.
            task = _cloudflare_task(item)
            if task is not None and task != "Text Generation":
                dropped_tasks[task] = dropped_tasks.get(task, 0) + 1
                continue
            if _cloudflare_requires_paid(item):
                dropped_paid += 1
                continue
            if any(marker in name.lower() for marker in self._SKIP):
                continue
            out.append({"id": name, **_cloudflare_stated(item)})
        log.info("cloudflare: %d chat models discovered "
                 "(dropped non-chat tasks %s, workers-paid %d)",
                 len(out), dropped_tasks, dropped_paid)
        items = [i for i in payload.get("result") or [] if isinstance(i, dict)]
        if items:
            log.info("cloudflare: payload shape %s",
                     ",".join(payload_shape(items)))
            samples = {}
            for item in items:
                props = item.get("properties")
                if isinstance(props, list):
                    for prop in props:
                        if isinstance(prop, dict) and prop.get(
                                "property_id") in ("context_window",
                                                   "function_calling",
                                                   "vision"):
                            samples.setdefault(
                                prop["property_id"],
                                repr(prop)[:200])
            if samples:
                log.info("cloudflare: stated samples %s", samples)
        return out

    def probe(self, model_id: str) -> dict:
        result = empty_probe()
        status, payload, latency, _headers = self.post_chat(
            self._api(f"/ai/run/{model_id}"),
            self.key,
            {"messages": [{"role": "user", "content": "ping"}], "max_tokens": 5},
            timeout=config.PROBE_TIMEOUT,
        )
        result["latency_ms"] = latency
        if status is None:
            return result
        if status == 200 and isinstance(payload, dict) and payload.get("success") is not False:
            inner = payload.get("result")
            if isinstance(inner, dict) and isinstance(inner.get("response"), str):
                result["outcome"] = "ok"
                result["echoed_model"] = model_id
                return result
            result["outcome"] = "ok"
            return result
        body = str(payload)[:300] if payload is not None else ""
        from ..verifier import _classify
        result["outcome"] = _classify(status, body)
        if result["outcome"] != "ok":
            result["detail"] = probe_failure_detail(status, payload)
            log.info("%s: probe %s -> %s (%s)", self.spec.provider_id,
                     model_id, result["outcome"], result["detail"])
        return result


class ZaiAdapter(OpenAICompatAdapter):
    """Fixed $0 set (verified live 2026-12-02). A 429 with code 1305 is
    provider overload = transient, never dead — the shared classifier
    already maps 429 -> transient."""

    FIXED = [
        {"id": "glm-4.5-flash", "context_length": 131072, "supports_tools": None},
        {"id": "glm-4.7-flash", "context_length": 200000, "supports_tools": None},
        {"id": "glm-4.6v-flash", "context_length": 131072, "supports_tools": None},
    ]

    def __init__(self):
        spec = ProviderSpec(
            provider_id="zai", name="Z.ai (Zhipu)",
            base_url="https://api.z.ai/api/paas/v4",
            claim_url="https://z.ai",
            key_env="ZAI_API_KEY",
            default_billing=dict(_FREE_BILLING),
        )
        super().__init__(
            spec,
            "https://api.z.ai/api/paas/v4/models",
            "https://api.z.ai/api/paas/v4/chat/completions",
            lambda raw: True,
        )

    def discover(self) -> list[dict]:
        return self.discover_fixed(self.FIXED)


class NvidiaAdapter(OpenAICompatAdapter):
    """NVIDIA NIM free endpoints. The /v1/models list carries no price
    field; free-endpoint models are discovered from the list and proven by
    live probe (drain-capped, 72h reverify). Non-chat endpoints filtered.
    """

    _SKIP = ("embed", "rerank", "bge", "nvclip", "riva", "parakeet", "canary",
             "deplot", "kosmos", "neva", "vila", "sdxl", "flux", "edify",
             "diffusion", "gliner", "nv-grounding", "ocr", "paddle")

    def _is_chat(self, raw: dict) -> bool:
        mid = raw.get("id")
        return isinstance(mid, str) and not any(m in mid.lower() for m in self._SKIP)

    def __init__(self):
        spec = ProviderSpec(
            provider_id="nvidia", name="NVIDIA NIM",
            base_url="https://integrate.api.nvidia.com/v1",
            claim_url="https://build.nvidia.com",
            key_env="NVIDIA_API_KEY",
            reverify_interval_secs=config.REVERIFY_INTERVAL_LARGE_SECS,
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "requests", "rpm": 40, "limit_source": "docs"},
        )
        super().__init__(
            spec,
            "https://integrate.api.nvidia.com/v1/models",
            config.NVIDIA_CHAT_URL,
            self._is_chat,
        )


class KiloAdapter(OpenAICompatAdapter):
    """Kilo Gateway: keyless :free models (+ optional key for headroom)."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="kilo", name="Kilo Gateway",
            base_url="https://api.kilo.ai/api/gateway",
            claim_url="https://kilo.ai",
            requires_key=False,
            key_env="KILO_API_KEY",
            keyless_name="Kilo Gateway",
            keyless_base_url="https://api.kilo.ai/api/gateway",
            keyless_check_url="https://api.kilo.ai/api/gateway/models",
            default_billing=dict(_FREE_BILLING),

            default_limits={"limit_basis": "requests", "rph": 200, "reset_window": "hourly", "limit_source": "docs",
                            "limit_note": "200 req/hour per IP anonymous (docs); signed-in per-account numeric unpublished"},
        )
        super().__init__(
            spec,
            "https://api.kilo.ai/api/gateway/models",
            "https://api.kilo.ai/api/gateway/chat/completions",
            lambda raw: isinstance(raw.get("id"), str)
            and (raw["id"].endswith(":free") or raw["id"] == "kilo-auto/free"),
        )


class Llm7Adapter(OpenAICompatAdapter):
    """LLM7: anonymous free tier = the `turbo` chat models. /models now
    carries tier + pricing (verified live 2026-12-16): the 88 `pro`
    models are paid (anonymous probe -> 401 missing key, or 402 pro
    access required), while the 4 `turbo` chat models are the free set
    (anonymous probe -> 200, or 429 quota_exceeded when the per-IP free
    allowance is exhausted). The old accept-all marker admitted all 93
    models and the drain starved on the alphabetically-first gated
    ones, publishing nothing."""

    def __init__(self):
        spec = ProviderSpec(
            provider_id="llm7", name="LLM7",
            base_url="https://api.llm7.io/v1",
            claim_url="https://llm7.io",
            requires_key=False,
            key_env="LLM7_API_KEY",
            keyless_name="LLM7",
            keyless_base_url="https://api.llm7.io/v1",
            keyless_check_url="https://api.llm7.io/v1/models",
            default_billing=dict(_FREE_BILLING),
        )
        super().__init__(
            spec,
            "https://api.llm7.io/v1/models",
            "https://api.llm7.io/v1/chat/completions",
            lambda raw: isinstance(raw.get("id"), str)
            and raw.get("tier") == "turbo"
            and raw.get("model_type") == "chat",
        )

    def normalize_model(self, raw: dict) -> dict | None:
        model = super().normalize_model(raw)
        if model is None:
            return None
        window = raw.get("context_window")
        if isinstance(window, dict) and isinstance(window.get("tokens"), int):
            model["context_length"] = window["tokens"]
        if isinstance(raw.get("tools_calling"), bool):
            model["supports_tools"] = raw["tools_calling"]
        return model
