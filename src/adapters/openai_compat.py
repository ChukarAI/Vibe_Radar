"""Generic OpenAI-compatible adapter: /models discovery + chat probes.

Most Wave 1 gateways speak this shape; each concrete adapter only supplies
its URLs and its free-marker predicate (suffix, zero price, fixed set…).
Classification reuses the verifier's outcome vocabulary so adapters and the
OpenRouter pipeline agree on what ok/dead/transient/auth mean.
"""
import logging
import re
import time

from .. import config
from ..verifier import _classify, _measured_limits
from .base import (BaseAdapter, ProviderSpec, empty_probe,
                   non_chat_family, payload_shape, stated_non_chat,
                   stated_samples)

log = logging.getLogger(__name__)


def _modalities(value) -> list | None:
    """Modality list from a list or a comma/plus string (AiHubMix states
    input_modalities as "text,image"); None when nothing is stated."""
    if isinstance(value, list):
        mods = [m.strip().lower() for m in value if isinstance(m, str) and m.strip()]
        return mods or None
    if isinstance(value, str) and value.strip():
        mods = [m.strip().lower() for m in value.replace("+", ",").split(",")
                if m.strip()]
        return mods or None
    return None


def _supports_vision(raw: dict):
    """True/False only when provider metadata states it; else None.

    Shapes seen live: architecture.input_modalities (OpenRouter-style),
    architecture.modality "text+vision" (Cerebras), input_modalities as a
    list or comma string (AiHubMix), capabilities.vision and
    vision/supports_vision booleans. Name-based guessing is never used.
    """
    arch = raw.get("architecture")
    if isinstance(arch, dict):
        mods = _modalities(arch.get("input_modalities"))
        if mods:
            return "image" in mods
        mods = _modalities(arch.get("modality"))
        if mods:
            return "image" in mods or "vision" in mods
    for key in ("input_modalities", "modalities"):
        value = raw.get(key)
        # Kenari/LLM7 state modalities as {"input": [...], "output": [...]}
        # (payload shape, sweep 50308549677); BytePlus ModelArk uses
        # {"input_modalities": [...], "output_modalities": [...]}
        # (keyed /models shape, verified 2026-12-23).
        if isinstance(value, dict):
            value = value.get("input") or value.get("input_modalities")
        mods = _modalities(value)
        if mods:
            return "image" in mods
    caps = raw.get("capabilities")
    if isinstance(caps, dict) and isinstance(caps.get("vision"), bool):
        return caps["vision"]
    for key in ("supports_vision", "vision"):
        if isinstance(raw.get(key), bool):
            return raw[key]
    return None


def _supports_tools(raw: dict):
    """True/False only when provider metadata states it; else None.

    Shapes seen live: supported_parameters list (OpenRouter-style; absence
    from the stated list is a stated False), tool_call boolean (AiHubMix),
    tools_calling boolean (LLM7), supports_tool_calling boolean (Requesty,
    2026-12-18), tools boolean (Pollinations), capabilities.tools/
    function_calling booleans (Cerebras). A supported_parameters dict
    (Cerebras) only counts when it carries an explicit boolean tools entry.
    """
    params = raw.get("supported_parameters")
    if isinstance(params, list):
        return "tools" in params
    if isinstance(params, dict) and isinstance(params.get("tools"), bool):
        return params["tools"]
    for key in ("tool_call", "tools_calling", "supports_tools",
                "supports_tool_calling", "tools", "function_call"):
        if isinstance(raw.get(key), bool):
            return raw[key]
    caps = raw.get("capabilities")
    if isinstance(caps, dict):
        for key in ("tools", "function_calling"):
            if isinstance(caps.get(key), bool):
                return caps[key]
    # Groq states supported_features: ["tools", "json_mode", ...]
    # (sweep 50309264586). Presence is a stated True; absence from a
    # highlights list is not a stated False, so it stays None.
    features = raw.get("supported_features")
    if isinstance(features, list) and (
            "tools" in features or "function_calling" in features):
        return True
    return None


def _context_length(raw: dict) -> int:
    """Stated context window in tokens; 0 when nothing is stated.

    Shapes seen live: context_length/context/max_context_length,
    limits.max_context_length (Cerebras), context_window as an int or a
    {"tokens": n} dict (LLM7).
    """
    candidates = [raw.get("context_length"), raw.get("context"),
                  raw.get("max_context_length"),
                  raw.get("input_token_limit")]  # Gemini native shape
    limits = raw.get("limits")
    if isinstance(limits, dict):
        candidates += [limits.get("max_context_length"),
                       limits.get("context_length")]
    window = raw.get("context_window")
    candidates.append(window.get("tokens") if isinstance(window, dict) else window)
    for value in candidates:
        parsed = _int_value(value)
        if parsed > 0:
            return parsed
    return 0


def stated_metadata(raw: dict, model_id: str) -> dict:
    """Discovery entry carrying only metadata the provider itself states."""
    return {
        "id": model_id,
        "context_length": _context_length(raw),
        "supports_tools": _supports_tools(raw),
        "supports_vision": _supports_vision(raw),
    }

_TOOL_DEF = [
    {
        "type": "function",
        "function": {
            "name": "get_time",
            "description": "Return the current time",
            "parameters": {"type": "object", "properties": {}},
        },
    }
]


def _int_value(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def payload_outcome(status, payload) -> str:
    """Classify an OpenAI-compatible chat response (status + parsed body)."""
    if status is None:
        return "transient"
    if status != 200:
        body = ""
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                body = str(err.get("message", ""))
            elif err:
                body = str(err)
        lowered = body.lower()
        if status in (402, 403) and any(
                phrase in lowered for phrase in (
                    "insufficient credits", "usage tier",
                    "payment_required", "top up")):
            # Per-model paywall on a free-marker model (byNara 2026-12-17:
            # -free id gated behind a top-up tier; paid ids 402). Not a
            # credential failure — this model is simply not free for
            # this account, so it must not auth-hold the whole provider.
            return "dead"
        return _classify(status, body)
    if not isinstance(payload, dict):
        return "transient"
    err = payload.get("error")
    choices = payload.get("choices")
    valid = isinstance(choices, list) and bool(choices) and isinstance(choices[0], dict)
    if err and not valid:
        code = err.get("code") if isinstance(err, dict) else None
        msg = err.get("message", "") if isinstance(err, dict) else str(err)
        try:
            code = int(code)
        except (TypeError, ValueError, OverflowError):
            code = 500
        return _classify(code, str(msg))
    return "ok" if valid else "transient"


_TOKEN_LIKE = re.compile(r"[A-Za-z0-9_\-]{24,}")


def probe_failure_detail(status, payload) -> str:
    """One-line, log-safe reason for a non-ok probe.

    Sweep logs used to show only the outcome word, so a provider whose
    models kept expiring as "transient" (OrcaRouter, 2026-12-19: both
    -free models struck out with no status anywhere in the log) could
    not be diagnosed without a key. Status + error code/type + a
    truncated message, with token-like substrings redacted — provider
    error text must never echo a credential into the log."""
    parts = [f"status={status}"]
    err = payload.get("error") if isinstance(payload, dict) else None
    if err is None and isinstance(payload, dict):
        errors = payload.get("errors")  # Cloudflare shape
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            err = errors[0]
    message = ""
    if isinstance(err, dict):
        for key in ("code", "type"):
            value = err.get(key)
            if isinstance(value, (str, int)) and str(value):
                parts.append(f"{key}={_TOKEN_LIKE.sub('<redacted>', str(value))[:64]}")
        message = str(err.get("message", "") or "")
    elif err:
        message = str(err)
    elif isinstance(payload, dict):
        message = str(payload.get("message", "") or "")
    message = " ".join(_TOKEN_LIKE.sub("<redacted>", message).split())[:160]
    if message:
        parts.append(f"message={message!r}")
    return " ".join(parts)


class OpenAICompatAdapter(BaseAdapter):
    models_url = ""
    chat_url = ""

    def __init__(self, spec: ProviderSpec, models_url: str, chat_url: str, marker):
        super().__init__(spec)
        self.models_url = models_url
        self.chat_url = chat_url
        self._marker = marker  # callable(raw_model_dict) -> bool
        self._last_probe_at = 0.0

    def _pace(self) -> None:
        """Honor per-provider pacing (Airforce: 1 RPM -> 61s between probes)."""
        pacing = self.spec.probe_pacing_secs
        if pacing:
            wait = pacing - (time.time() - self._last_probe_at)
            if wait > 0:
                time.sleep(wait)
        self._last_probe_at = time.time()

    # -- discovery ---------------------------------------------------------
    def fetch_models_payload(self):
        """GET the models list with key rotation on auth. -> list[dict]"""
        attempts = max(1, len(self.keys)) if self.spec.requires_key else 2
        for _ in range(attempts):
            status, payload = self.get_json(self.models_url, key=self.key)
            if status in (401, 402, 403) and self.rotate_key():
                continue
            if status in (401, 403) and not self.spec.requires_key \
                    and self.key:
                # Invalid optional key on a keyless provider: retry
                # anonymous instead of reporting discovery failure.
                self.reject_key()
                continue
            if status != 200:
                log.info("%s: models fetch -> %s", self.spec.provider_id, status)
                return []
            # Typhoon answers 200 with a bare list, not {"data": [...]}
            # (sweep 50343437500); accept both shapes.
            data = payload.get("data") if isinstance(payload, dict) else payload
            return [m for m in data if isinstance(m, dict)] if isinstance(data, list) else []
        return []

    def normalize_model(self, raw: dict) -> dict | None:
        mid = raw.get("id")
        if not isinstance(mid, str) or not mid:
            return None
        return stated_metadata(raw, mid)

    def _log_payload_shape(self, rows) -> None:
        """Shape + allowlisted stated samples for sweep-log diagnostics."""
        if not rows:
            return
        log.info("%s: payload shape %s", self.spec.provider_id,
                 ",".join(payload_shape(rows)))
        samples = stated_samples(rows, (
            "context_window", "modalities", "endpoint_capabilities",
            "supported_endpoint_types", "supported_features",
            "function_call", "input_token_limit", "output_token_limit",
            "supported_generation_methods"))
        if samples:
            log.info("%s: stated samples %s", self.spec.provider_id,
                     samples)

    def discover(self) -> list[dict]:
        out = []
        marked = []
        dropped_non_chat = 0
        rows = self.fetch_models_payload()
        for raw in rows:
            if not self._marker(raw):
                continue
            # A free marker is not chat-ness: guard/music families and
            # provider-stated non-chat types/outputs never publish
            # (2026-12-19 audit: 17/202 published models were not chat).
            if stated_non_chat(raw) or non_chat_family(raw.get("id") or ""):
                dropped_non_chat += 1
                continue
            marked.append(raw)
            model = self.normalize_model(raw)
            if model:
                out.append(model)
        # Row count + shape of ALL rows when the marker matched none:
        # Empero dropped 3 -> 0 free chat models (2026-12-27) and the
        # sweep log could not tell marker drift from a genuinely
        # empty free list or a failed fetch (shape logged marked rows
        # only, and there were none). discover_fixed already falls
        # back to all rows the same way.
        log.info("%s: %d free models discovered of %d rows "
                 "(dropped %d non-chat)",
                 self.spec.provider_id, len(out), len(rows),
                 dropped_non_chat)
        self._log_payload_shape(marked or rows)
        return out

    def discover_fixed(self, fixed: list[dict]) -> list[dict]:
        """Fixed free set + stated-metadata overlay from /models.

        The fixed set stays authoritative (never adds/drops models);
        the payload fetch is best-effort and only fills fields the
        fixed entry leaves empty (context 0, tools/vision None) with
        values the provider itself states. Shape is logged either way
        so parser gaps are visible in the sweep log (fixed-set
        providers previously never fetched, so nothing was stated).

        When the fetch returns rows, each fixed model is also stamped
        upstream_listed True/False: a fixed id the provider no longer
        lists (typhoon-v2.1-12b-instruct, absent from /models while
        docs still claim it, 2026-12-18/19) must be visible in the
        catalog instead of silently riding the fixed set forever.
        No rows (fetch failed / auth) leaves the stamp unset (None):
        absence of evidence is never published as delisting.
        """
        out = [dict(m) for m in fixed]
        try:
            rows = self.fetch_models_payload()
        except Exception:  # fetch is non-fatal by contract; belt+braces
            rows = []
        if not rows:
            return out
        by_id = {}
        for raw in rows:
            rid = raw.get("id")
            if isinstance(rid, str) and rid:
                by_id[rid] = raw
                # Gemini native ids arrive as "models/<id>"; Z.ai lists
                # capitalized ids (13 rows, 0 exact matches, sweep
                # 50343437500), so match case-insensitively too.
                by_id.setdefault(rid.rsplit("/", 1)[-1], raw)
                by_id.setdefault(rid.lower(), raw)
                by_id.setdefault(rid.rsplit("/", 1)[-1].lower(), raw)
        matched = []
        for model in out:
            raw = by_id.get(model["id"]) or by_id.get(model["id"].lower())
            model["upstream_listed"] = raw is not None
            if raw is None:
                continue
            matched.append(raw)
            stated = stated_metadata(raw, model["id"])
            if not model.get("context_length") and stated["context_length"]:
                model["context_length"] = stated["context_length"]
            for field in ("supports_tools", "supports_vision"):
                if model.get(field) is None and stated[field] is not None:
                    model[field] = stated[field]
        log.info("%s: fixed set %d, /models rows %d, matched %d",
                 self.spec.provider_id, len(out), len(rows), len(matched))
        if len(matched) < len(out):
            log.info("%s: fixed ids not listed upstream %s",
                     self.spec.provider_id,
                     [m["id"] for m in out if not m["upstream_listed"]])
            # Public catalog ids only: shows why a fixed id missed
            # (renamed/capitalized) instead of guessing next wave.
            log.info("%s: row id sample %s", self.spec.provider_id,
                     [r.get("id") for r in rows[:15]
                      if isinstance(r.get("id"), str)])
        self._log_payload_shape(matched or rows)
        return out

    # -- probing -------------------------------------------------------------
    def probe(self, model_id: str) -> dict:
        result = empty_probe()
        self._pace()
        attempts = max(1, len(self.keys)) if self.spec.requires_key else 2
        status = payload = None
        for _ in range(attempts):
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
            result["measured_limits"] = _measured_limits(_HeaderView(headers))
            outcome = payload_outcome(status, payload)
            result["outcome"] = outcome
            if outcome == "auth" and self.rotate_key():
                continue
            if outcome == "auth" and not self.spec.requires_key \
                    and self.key:
                # Invalid optional key on a keyless provider (LLM7
                # 2026-12-23): the anonymous route is the published
                # truth, so retry keyless before stamping auth.
                self.reject_key()
                continue
            break
        if result["outcome"] != "ok":
            result["detail"] = probe_failure_detail(status, payload)
            log.info("%s: probe %s -> %s (%s)", self.spec.provider_id,
                     model_id, result["outcome"], result["detail"])
        if result["outcome"] != "ok" or not isinstance(payload, dict):
            return result
        echoed = payload.get("model")
        result["echoed_model"] = echoed if isinstance(echoed, str) else None
        usage = payload.get("usage")
        if isinstance(usage, dict):
            tokens = usage.get("prompt_tokens")
            result["prompt_tokens"] = tokens if isinstance(tokens, int) else None
        result["supports_tools"] = self._probe_tools(model_id)
        return result

    def _probe_tools(self, model_id: str):
        status, payload, _latency, _headers = self.post_chat(
            self.chat_url,
            self.key,
            {
                "model": model_id,
                "max_tokens": 32,
                "messages": [{"role": "user", "content": "Call the get_time tool now."}],
                "tools": _TOOL_DEF,
                "tool_choice": "required",
            },
            timeout=config.PROBE_TIMEOUT,
        )
        if payload_outcome(status, payload) != "ok" or not isinstance(payload, dict):
            return None
        choices = payload.get("choices") or []
        if choices and isinstance(choices[0], dict):
            message = choices[0].get("message") or {}
            tool_calls = message.get("tool_calls") if isinstance(message, dict) else None
            return isinstance(tool_calls, list) and bool(tool_calls)
        return None

    # -- identity Phase 2 support ---------------------------------------------
    def chat_once(self, model_id: str, prompt: str, max_tokens: int = 64):
        """One raw chat call for identity canaries.

        Returns (outcome, text, prompt_tokens, echoed_model).
        """
        body = {
            "model": model_id,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        status, payload, _latency, _headers = self.post_chat(
            self.chat_url, self.key, body, timeout=config.PROBE_TIMEOUT,
        )
        outcome = payload_outcome(status, payload)
        if outcome == "auth" and not self.spec.requires_key and self.key:
            self.reject_key()
            status, payload, _latency, _headers = self.post_chat(
                self.chat_url, None, body, timeout=config.PROBE_TIMEOUT,
            )
            outcome = payload_outcome(status, payload)
        text, tokens, echoed = "", None, None
        if isinstance(payload, dict):
            echoed = payload.get("model") if isinstance(payload.get("model"), str) else None
            usage = payload.get("usage")
            if isinstance(usage, dict) and isinstance(usage.get("prompt_tokens"), int):
                tokens = usage["prompt_tokens"]
            choices = payload.get("choices") or []
            if choices and isinstance(choices[0], dict):
                message = choices[0].get("message") or {}
                content = message.get("content") if isinstance(message, dict) else None
                text = content if isinstance(content, str) else ""
        return outcome, text, tokens, echoed


class _HeaderView:
    """Adapt a plain headers dict to the .get() shape _measured_limits wants."""

    def __init__(self, headers):
        self._headers = headers or {}

    def get(self, name, default=None):
        for key, value in self._headers.items():
            if key.lower() == name.lower():
                return value
        return default
