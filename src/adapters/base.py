"""Adapter framework base: one provider = one adapter.

An adapter knows how to DISCOVER a provider's free models and how to PROBE
one model for liveness. Everything is non-fatal: a missing key, a network
error, or an unexpected payload shape degrades to "skip this provider this
run" — an adapter must never break the sweep.

Probe results share the verifier's outcome vocabulary:
  ok / dead / transient / auth   (see src/verifier.py)
plus identity-check raw material (echoed model id, latency, prompt tokens).
"""
import logging
import time
from dataclasses import dataclass, field

import requests

from .. import config

log = logging.getLogger(__name__)

# probe_mode values
PROBE_LIVE = "live"                # probe every candidate (drain-capped)
PROBE_CANARY = "canary"            # probe <= N representative models only
PROBE_CATALOG_ONLY = "catalog_only"  # never probe; sync the catalog as an Offer
PROBE_PROMO_WATCH = "promo_watch"  # rotating slice of promo candidates, daily


# Model families that are never chat models, whatever a provider's
# free marker says (live audit 2026-12-19, 202 published): safety
# classifiers (Groq llama-prompt-guard-2-22m/86m + gpt-oss-safeguard-20b,
# Cloudflare llama-guard-3-8b — stated task "Text Generation", so the
# task filter kept it) and music generation (Cline google/lyria-3/4,
# prompt/completion priced 0 but $0.04-$0.10 per song upstream).
# Router must never be assigned a guard/music model for a chat turn.
# NVIDIA's free catalog also lists its guard/decision line
# (llama-3.1-nemoguard-8b-topic-control, llama-3.1-nemotron-safety-
# guard-8b-v3, nemotron-3.5-decision-8b, perplexity pplx-decider
# — probed dead 2026-12-21, but
# a guard model that ever answers 200 must still never publish as
# chat, and probing them burns the identity/probe budget each sweep).
NON_CHAT_FAMILY_MARKERS = ("prompt-guard", "llama-guard", "safeguard",
                           "lyria", "nemoguard", "safety-guard",
                           "topic-control", "-decision", "decider")


def non_chat_family(model_id: str) -> bool:
    lowered = (model_id or "").lower()
    return any(marker in lowered for marker in NON_CHAT_FAMILY_MARKERS)


def _stated_set(value) -> set:
    """Comma/plus string or list -> lowercased token set (empty if unstated)."""
    if isinstance(value, str):
        parts = value.replace("+", ",").split(",")
    elif isinstance(value, list):
        parts = [v for v in value if isinstance(v, str)]
    else:
        return set()
    return {p.strip().lower() for p in parts if p.strip()}


def stated_non_chat(raw: dict) -> bool:
    """True only when provider metadata itself states a non-chat model.

    Shapes seen live 2026-12-19: AiHubMix `types` ("llm" is chat;
    "decision"/"video"/"image_generation"/"ocr"/"embedding"/"tts"/
    "rerank"/"stt"/"moderation" are not — 10 of its 48 free rows were
    non-llm and published as chat), and output modalities
    (architecture.output_modalities / output_modalities /
    modalities.output) with no "text" output (LLM7 image/video/json
    rows, OrcaRouter video). Text+audio/image output stays: voice and
    image chat models still answer a chat turn, and the music family
    is excluded by name above. Nothing stated -> False, never guessed.
    """
    types = _stated_set(raw.get("types"))
    if types and not types & {"llm", "chat", "text-generation",
                              "text_generation"}:
        return True
    outputs = set()
    arch = raw.get("architecture")
    if isinstance(arch, dict):
        outputs = _stated_set(arch.get("output_modalities"))
    if not outputs:
        outputs = _stated_set(raw.get("output_modalities"))
    if not outputs and isinstance(raw.get("modalities"), dict):
        outputs = _stated_set(raw["modalities"].get("output"))
    return bool(outputs) and "text" not in outputs


def role_hint(model_id: str, supports_vision=None) -> str:
    lowered = (model_id or "").lower()
    if any(marker in lowered for marker in ("coder", "codestral", "dev", "code")):
        return "code"
    # A stated supports_vision=False on this route beats the name: the
    # model may be multimodal elsewhere, but this provider says the
    # route takes no images, so routing vision work here would fail
    # (live audit 2026-12-22: requesty nemotron-3-nano-omni published
    # role_hint=vision with supports_vision=False stated per-model).
    if supports_vision is not False and any(
            marker in lowered for marker in ("vl", "vision", "omni", "image")):
        return "vision"
    return "chat"


def payload_shape(items) -> list:
    """Sorted key-shape of catalog rows, for sweep-log diagnostics.

    Names only, never values: top-level keys, one level of nested dict
    keys as ``key.sub``, and ``properties[].property_id`` values (those
    are schema names, e.g. Cloudflare Workers AI). Lets a sweep log show
    exactly which stated-metadata shapes a provider sends, so parser
    gaps are fixed from evidence instead of guessed.
    """
    shape = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        for key, value in item.items():
            if not isinstance(key, str):
                continue
            shape.add(key)
            if isinstance(value, dict):
                shape.update(f"{key}.{sub}" for sub in value
                             if isinstance(sub, str))
            elif key == "properties" and isinstance(value, list):
                for prop in value:
                    if isinstance(prop, dict) and isinstance(
                            prop.get("property_id"), str):
                        shape.add(f"properties:{prop['property_id']}")
    return sorted(shape)


def stated_samples(items, keys) -> dict:
    """First sample value per key across catalog rows (truncated repr).

    Catalog metadata only — callers pass an explicit allowlist of
    stated-metadata keys, never credential-shaped fields. Used to learn
    a provider's value format (e.g. "131072 tokens" vs 131072) from the
    sweep log before broadening a parser.
    """
    samples = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        for key in keys:
            if key not in samples and item.get(key) is not None:
                samples[key] = repr(item[key])[:160]
    return samples


def empty_probe() -> dict:
    return {
        "outcome": "transient",
        "supports_tools": None,
        "measured_limits": {},
        "quota": False,
        "latency_ms": None,
        "echoed_model": None,
        "prompt_tokens": None,
        # Log-safe failure reason (probe_failure_detail); multi uses it
        # to tell an account gate from model unreliability.
        "detail": None,
    }


@dataclass
class ProviderSpec:
    provider_id: str
    name: str
    base_url: str            # API base shown in providers_catalog[]
    claim_url: str           # human signup/models page
    access_section: str = "truly_free"
    requires_key: bool = True
    key_env: str | None = None          # primary secret env name
    extra_env: tuple = ()               # e.g. Cloudflare account id env
    probe_mode: str = PROBE_LIVE
    reverify_interval_secs: int = 86400
    canary_limit: int = 2
    # Per-provider overrides (0 = global default). Airforce: 1 RPM, so it
    # caps at 2 new probes per sweep and paces 61s between probes.
    max_new_probes_per_run: int = 0
    probe_pacing_secs: float = 0
    # Router-feed wire format for this provider's chat endpoint.
    wire_format: str = "openai_compat"
    user_agent: str = ""                # "" -> config.USER_AGENT
    default_billing: dict = field(default_factory=dict)
    default_tiers: list = field(default_factory=list)
    default_limits: dict = field(default_factory=dict)
    # Per-model stated limits overriding default_limits (e.g. a promo
    # model whose grant/pool terms differ from the provider plan).
    model_limits: dict = field(default_factory=dict)
    # When True and no key is configured, the adapter downgrades itself
    # to catalog_only so zero-spend discovery still runs today.
    keyless_fallback: bool = False
    # Keyless providers (Kilo, LLM7) are ALSO emitted in keyless_endpoints[]
    # once verified, so Vibe Router can use them with no key at all.
    keyless_name: str = ""
    keyless_base_url: str = ""
    keyless_check_url: str = ""

    @property
    def trust_tier(self) -> str:
        return config.TRUST_TIERS.get(self.provider_id, "B")


class BaseAdapter:
    """HTTP + key-rotation plumbing shared by every adapter."""

    spec: ProviderSpec

    def __init__(self, spec: ProviderSpec):
        self.spec = spec
        # True once a primary catalog fetch answered 200 this run, even
        # when it legitimately held zero free models (Novita/TokenRa/
        # Airforce, 2026-12-19: healthy-but-empty read as discovery
        # failure, so last_discovery_at aged 30-71h while discovery
        # succeeded every sweep). Auxiliary fetches opt out below.
        self.discovery_fetch_ok = False
        raw = config.env(spec.key_env) if spec.key_env else ""
        self.keys = config.parse_api_keys(raw)
        self._key_idx = 0
        # A keyless provider (requires_key=False) whose optional key is
        # rejected must fall back to anonymous calls instead of
        # auth-holding the whole provider (LLM7, 2026-12-23: a newly
        # added LLM7_API_KEY was invalid, and the keyed probe 401
        # stamped auth on a model that answers keyless).
        self.key_rejected = False
        self.extras = {name: config.env(name) for name in spec.extra_env}
        if spec.keyless_fallback and not self.keys:
            # Zero-spend today: sync the public catalog as an Offer until
            # a key arrives, then the runner switches to live probing.
            spec.probe_mode = PROBE_CATALOG_ONLY

    # -- configuration -----------------------------------------------------
    def configured(self) -> bool:
        # requires_key is the published truth about CALLING the provider.
        # keyless_fallback adapters may still sync a public catalog
        # without a key; that never makes the provider keyless.
        if self.spec.requires_key and not self.keys \
                and not self.spec.keyless_fallback:
            return False
        return all(self.extras.get(name) for name in self.spec.extra_env)

    # -- HTTP ---------------------------------------------------------------
    def _headers(self, key: str | None, extra: dict | None = None) -> dict:
        headers = {
            "User-Agent": self.spec.user_agent or config.USER_AGENT,
            "Content-Type": "application/json",
        }
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if extra:
            headers.update(extra)
        return headers

    def get_json(self, url: str, key: str | None = None, timeout: int | None = None,
                 counts_for_discovery: bool = True):
        """GET -> (status, parsed_json_or_None). Never raises.

        A 200 on a primary catalog fetch marks discovery as succeeded
        for this run (see discovery_fetch_ok); auxiliary fetches such
        as TokenRouter's public pricing page pass
        counts_for_discovery=False so they cannot mask a dead key on
        the real /models fetch and reset the stale clock.
        """
        try:
            resp = requests.get(
                url, headers=self._headers(key), timeout=timeout or config.HTTP_TIMEOUT
            )
        except requests.RequestException as exc:
            log.warning("%s GET %s failed: %s", self.spec.provider_id, url, exc)
            return None, None
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        if counts_for_discovery and resp.status_code == 200:
            self.discovery_fetch_ok = True
        return resp.status_code, payload

    def post_chat(self, url: str, key: str | None, body: dict, timeout: int | None = None):
        """POST -> (status, parsed_json_or_None, latency_ms, headers).

        Never raises; a network failure yields status None.
        """
        started = time.time()
        try:
            resp = requests.post(
                url,
                headers=self._headers(key),
                json=body,
                timeout=timeout or config.PROBE_TIMEOUT,
            )
        except requests.RequestException as exc:
            log.warning("%s POST %s failed: %s", self.spec.provider_id, url, exc)
            return None, None, int((time.time() - started) * 1000), {}
        latency_ms = int((time.time() - started) * 1000)
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        return resp.status_code, payload, latency_ms, resp.headers

    # -- key rotation ---------------------------------------------------------
    def rotate_key(self) -> bool:
        """Advance to the next configured key; True when one remains."""
        if self._key_idx + 1 < len(self.keys):
            self._key_idx += 1
            log.warning(
                "%s: rotating to key #%d (auth/quota on previous key)",
                self.spec.provider_id, self._key_idx + 1,
            )
            return True
        return False

    def reject_key(self) -> None:
        """Stop sending the configured key for the rest of this run.

        Only for keyless providers: an invalid optional key must never
        make a working anonymous endpoint look auth-gated."""
        if not self.key_rejected:
            self.key_rejected = True
            log.warning(
                "%s: configured key rejected; falling back to keyless",
                self.spec.provider_id,
            )

    @property
    def key(self) -> str | None:
        if self.keys and not self.key_rejected:
            return self.keys[self._key_idx]
        return None

    # -- interface ------------------------------------------------------------
    def discover(self) -> list[dict]:
        """Return candidate models: [{id, context_length, supports_tools}]."""
        raise NotImplementedError

    def probe(self, model_id: str) -> dict:
        """Live-probe one model; returns an empty_probe()-shaped dict."""
        raise NotImplementedError
