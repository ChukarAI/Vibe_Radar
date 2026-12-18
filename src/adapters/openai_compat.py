"""Generic OpenAI-compatible adapter: /models discovery + chat probes.

Most Wave 1 gateways speak this shape; each concrete adapter only supplies
its URLs and its free-marker predicate (suffix, zero price, fixed set…).
Classification reuses the verifier's outcome vocabulary so adapters and the
OpenRouter pipeline agree on what ok/dead/transient/auth mean.
"""
import logging
import time

from .. import config
from ..verifier import _classify, _measured_limits
from .base import BaseAdapter, ProviderSpec, empty_probe

log = logging.getLogger(__name__)


def _supports_vision(raw: dict):
    """True/False only when provider metadata states it; else None.

    Shapes seen: architecture.input_modalities (OpenRouter-style),
    input_modalities/modalities lists, vision/supports_vision booleans
    (Pollinations-style). Name-based guessing is never used.
    """
    arch = raw.get("architecture")
    if isinstance(arch, dict):
        mods = arch.get("input_modalities")
        if isinstance(mods, list) and mods:
            return "image" in mods
    for key in ("input_modalities", "modalities"):
        mods = raw.get(key)
        if isinstance(mods, list) and mods:
            return "image" in mods
    for key in ("supports_vision", "vision"):
        if isinstance(raw.get(key), bool):
            return raw[key]
    return None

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
        attempts = max(1, len(self.keys)) if self.spec.requires_key else 1
        for _ in range(attempts):
            status, payload = self.get_json(self.models_url, key=self.key)
            if status in (401, 402, 403) and self.rotate_key():
                continue
            if status != 200 or not isinstance(payload, dict):
                log.info("%s: models fetch -> %s", self.spec.provider_id, status)
                return []
            data = payload.get("data")
            return [m for m in data if isinstance(m, dict)] if isinstance(data, list) else []
        return []

    def normalize_model(self, raw: dict) -> dict | None:
        mid = raw.get("id")
        if not isinstance(mid, str) or not mid:
            return None
        params = raw.get("supported_parameters")
        tools = ("tools" in params) if isinstance(params, list) else None
        return {
            "id": mid,
            "context_length": _int_value(
                raw.get("context_length", raw.get("context", raw.get("max_context_length")))
            ),
            "supports_tools": tools,
            "supports_vision": _supports_vision(raw),
        }

    def discover(self) -> list[dict]:
        out = []
        for raw in self.fetch_models_payload():
            if not self._marker(raw):
                continue
            model = self.normalize_model(raw)
            if model:
                out.append(model)
        log.info("%s: %d free models discovered", self.spec.provider_id, len(out))
        return out

    # -- probing -------------------------------------------------------------
    def probe(self, model_id: str) -> dict:
        result = empty_probe()
        self._pace()
        attempts = max(1, len(self.keys)) if self.spec.requires_key else 1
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
            break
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
        status, payload, _latency, _headers = self.post_chat(
            self.chat_url,
            self.key,
            {
                "model": model_id,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=config.PROBE_TIMEOUT,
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
