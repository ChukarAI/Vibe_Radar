"""Live verification: minimal probes before publishing, plus catalog lifecycle.

Probe outcomes:
  ok        - HTTP 200, model is alive and free
  dead      - hard failure (404 / model-not-found / now-paid): expire now
  transient - 429 / 5xx / timeout: strike; expire after MAX_STRIKES runs
  auth      - 401/403/402 on our key (402 = account out of credits, a
              credential-level failure, not a model signal): inconclusive,
              never penalize the model
"""
import logging
import time

import requests

from . import config
from .extractor import (
    merge_measured_limits,
    normalize_billing,
    normalize_tiers,
)

log = logging.getLogger(__name__)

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


def _headers(api_key: str) -> dict:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/ChukarAI/Vibe_Radar",
        "X-Title": "Vibe Radar",
    }


def _classify(status: int, body: str) -> str:
    if status == 200:
        return "ok"
    if status in (401, 403, 402):
        # 402 = account out of credits; like 401/403 it says nothing about the
        # model itself. Non-destructive: keep entries, hold new deals.
        return "auth"
    if status == 404:
        return "dead"
    if status == 400:
        lowered = body.lower()
        if "not found" in lowered or "no longer" in lowered or "paid" in lowered or "not a valid model" in lowered:
            return "dead"
        return "transient"
    return "transient"


def _response_outcome(resp: requests.Response) -> str:
    """OpenRouter can return HTTP 200 with an {"error": ...} body (upstream
    provider failures). A 200 alone is not proof of liveness; choices must be
    a non-empty list of dicts."""
    if resp.status_code != 200:
        return _classify(resp.status_code, resp.text[:500])
    try:
        data = resp.json()
    except ValueError:
        return "transient"
    if not isinstance(data, dict):
        return "transient"
    err = data.get("error")
    choices = data.get("choices")
    valid_choices = isinstance(choices, list) and bool(choices) and isinstance(choices[0], dict)
    if err and not valid_choices:
        code = err.get("code") if isinstance(err, dict) else None
        msg = err.get("message", "") if isinstance(err, dict) else str(err)
        try:
            code = int(code)
        except (TypeError, ValueError, OverflowError):
            code = 500
        return _classify(code, str(msg))
    if not valid_choices:
        return "transient"
    return "ok"


def _first_choice(resp: requests.Response) -> dict | None:
    try:
        choices = resp.json().get("choices")
    except (ValueError, AttributeError):
        return None
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        return choices[0]
    return None


def _header_int(headers, name: str) -> int | None:
    if headers is None or not hasattr(headers, "get"):
        return None
    try:
        return int(headers.get(name))
    except (TypeError, ValueError, OverflowError):
        return None


def _measured_limits(resp: requests.Response) -> dict:
    """Real rate-limit ceilings from response headers, when present."""
    headers = getattr(resp, "headers", None)
    out = {}
    rpm = _header_int(headers, "x-ratelimit-limit-requests")
    tpm = _header_int(headers, "x-ratelimit-limit-tokens")
    if rpm is not None:
        out["rpm"] = rpm
    if tpm is not None:
        out["tpm"] = tpm
    if out:
        out["limit_source"] = "measured"
    return out


def _is_account_quota(resp: requests.Response) -> bool:
    """A 429 that is the ACCOUNT's daily quota, not per-model throttling."""
    headers = getattr(resp, "headers", None)
    remaining = None
    if headers is not None and hasattr(headers, "get"):
        remaining = headers.get("x-ratelimit-remaining-requests")
    if str(remaining) == "0":
        return True
    body = (getattr(resp, "text", "") or "")[:500].lower()
    return "daily" in body or "per day" in body


def probe_model(openrouter_id: str, api_key: str) -> dict:
    """Minimal liveness probe (max_tokens 5) + small tool-call check."""
    result = {"outcome": "transient", "supports_tools": None, "measured_limits": {}, "quota": False}
    try:
        resp = requests.post(
            config.OPENROUTER_CHAT_URL,
            headers=_headers(api_key),
            json={
                "model": openrouter_id,
                "max_tokens": 5,
                "messages": [{"role": "user", "content": "ping"}],
            },
            timeout=config.PROBE_TIMEOUT,
        )
        result["outcome"] = _response_outcome(resp)
        result["measured_limits"] = _measured_limits(resp)
        if resp.status_code == 429:
            result["quota"] = _is_account_quota(resp)
        if result["outcome"] != "ok":
            log.info("Probe %s -> %s (HTTP %d)", openrouter_id, result["outcome"], resp.status_code)
            return result
    except requests.RequestException as exc:
        log.warning("Probe %s network error: %s", openrouter_id, exc)
        return result

    try:
        resp = requests.post(
            config.OPENROUTER_CHAT_URL,
            headers=_headers(api_key),
            json={
                "model": openrouter_id,
                "max_tokens": 32,
                "messages": [{"role": "user", "content": "Call the get_time tool now."}],
                "tools": _TOOL_DEF,
                "tool_choice": "required",
            },
            timeout=config.PROBE_TIMEOUT,
        )
        if _response_outcome(resp) == "ok":
            choice = _first_choice(resp)
            message = choice.get("message", {}) if choice else {}
            tool_calls = message.get("tool_calls") if isinstance(message, dict) else None
            result["supports_tools"] = isinstance(tool_calls, list) and bool(tool_calls)
        elif resp.status_code in (200, 400):
            body = resp.text[:500].lower()
            if "tool" in body or "function" in body:
                result["supports_tools"] = False
    except requests.RequestException:
        pass  # liveness already confirmed; keep metadata fallback
    return result


def _normalize_keys(api_key) -> list[str]:
    """Accept a comma-separated secret string or an explicit key list."""
    if isinstance(api_key, (list, tuple)):
        return [k.strip() for k in api_key if isinstance(k, str) and k.strip()]
    return config.parse_api_keys(api_key if isinstance(api_key, str) else "")


def verify_new_deals(deals: list[dict], api_key, deadline: float | None = None) -> tuple[list[dict], list[dict]]:
    """Return (publishable, retryable) deals.

    Routable deals are publishable only after an `ok` live probe. Missing/auth
    credentials and transient failures are retryable, never a reason to publish
    unverified metadata. Dead probes are dropped until the source rediscovers
    them in a later ingestion cycle.

    Multi-key failover: when the active key hits `auth` (401/402/403) or its
    account-level daily quota (429), the SAME deal is re-probed with the next
    configured key (key indexes logged, never key values). Only when every
    key fails auth does the round abort with the existing non-destructive
    hold behaviour.
    """
    verified, retryable = [], []
    keys = _normalize_keys(api_key)
    if not keys:
        for deal in deals:
            if deal.get("routable") and deal.get("openrouter_id"):
                retryable.append(deal)
            else:
                verified.append(deal)
        if retryable:
            log.warning("OPENROUTER_API_KEY missing; %d routable deals held for retry", len(retryable))
        return verified, retryable

    key_idx = 0
    index = 0
    while index < len(deals):
        deal = deals[index]
        if not deal.get("routable") or not deal.get("openrouter_id"):
            verified.append(deal)
            index += 1
            continue
        if deadline is not None and index < len(deals) - 1 and time.time() > deadline:
            log.warning("Probe budget exhausted; holding remaining deals for retry")
            retryable.extend(deals[index:])
            break
        while True:
            probe = probe_model(deal["openrouter_id"], keys[key_idx])
            outcome = probe["outcome"]
            deal["_probe_outcome"] = outcome
            if probe.get("measured_limits"):
                deal["measured_limits"] = probe["measured_limits"]
            if outcome == "auth" or (outcome == "transient" and probe.get("quota")):
                if key_idx + 1 < len(keys):
                    reason = "auth failure" if outcome == "auth" else "daily quota exhausted"
                    log.warning(
                        "OpenRouter key #%d hit %s on %s; rotating to key #%d",
                        key_idx + 1, reason, deal["openrouter_id"], key_idx + 2,
                    )
                    key_idx += 1
                    continue
                if outcome == "auth":
                    # Every credential is failing — no per-model signal at
                    # all. Abort the round rather than mis-publishing.
                    log.error("OpenRouter auth failure on %s; aborting verification round", deal["openrouter_id"])
                    retryable.extend(deals[index:])
                    return verified, retryable
            break
        if outcome == "transient":
            log.info("Holding deal %s for retry (transient)", deal["openrouter_id"])
            retryable.append(deal)
        elif outcome == "ok":
            if probe["supports_tools"] is not None:
                deal["supports_tools"] = probe["supports_tools"]
            deal["last_verified"] = int(time.time())
            verified.append(deal)
        else:
            log.info("Dropping dead deal %s", deal["openrouter_id"])
        index += 1
    return verified, retryable


def _entry_from_deal(deal: dict) -> dict:
    now = int(time.time())
    return {
        "id": deal["openrouter_id"],
        "provider": deal["provider"],
        "model_id": deal["model_id"],
        "deal_type": deal["deal_type"],
        "context_length": deal.get("context_length", 0),
        "supports_tools": deal.get("supports_tools", False),
        "claim_url": deal["claim_url"],
        "summary": deal["summary"],
        "added_at": now,
        "last_verified": deal.get("last_verified", now),
        "billing": normalize_billing(deal.get("billing")),
        "tiers": normalize_tiers(deal.get("tiers")),
        "limits": merge_measured_limits(deal.get("limits"), deal.get("measured_limits")),
    }


def reverify_catalog(catalog: dict, state: dict, api_key, deadline: float | None = None) -> tuple[dict, list[dict]]:
    """Re-probe every catalog entry; return (updated_catalog, expired_entries).

    Multi-key: an `auth` outcome rotates to the next configured key and
    re-probes the same entry; only when all keys fail auth does the sweep
    keep the catalog unexpired, as before.
    """
    expired = []
    strikes = state["strikes"]
    auth_failed = False
    keys = _normalize_keys(api_key)
    key_idx = 0

    kept_models = []
    for index, entry in enumerate(catalog.get("provider_models", [])):
        if not keys:
            kept_models.append(entry)
            continue
        last_verified = entry.get("last_verified")
        if (
            isinstance(last_verified, (int, float))
            and last_verified
            and int(time.time()) - int(last_verified) < config.REVERIFY_INTERVAL_SECS
        ):
            # Fresh enough: skip the probe pair entirely this run. Entries
            # with no/zero last_verified are always probed.
            kept_models.append(entry)
            continue
        if deadline is not None and index < len(catalog["provider_models"]) - 1 and time.time() > deadline:
            log.warning("Reverification budget exhausted; keeping %d unverified entries", len(catalog["provider_models"]) - index)
            kept_models.extend(catalog["provider_models"][index:])
            break
        while True:
            probe = probe_model(entry["id"], keys[key_idx])
            outcome = probe["outcome"]
            if outcome == "auth" and key_idx + 1 < len(keys):
                log.warning(
                    "OpenRouter key #%d hit auth failure on %s; rotating to key #%d",
                    key_idx + 1, entry["id"], key_idx + 2,
                )
                key_idx += 1
                continue
            break
        if outcome == "ok":
            strikes.pop(entry["id"], None)
            entry["last_verified"] = int(time.time())
            if probe["supports_tools"] is not None:
                entry["supports_tools"] = probe["supports_tools"]
            if probe.get("measured_limits"):
                entry["limits"] = merge_measured_limits(entry.get("limits"), probe["measured_limits"])
            kept_models.append(entry)
        elif outcome == "auth":
            # Credential-level failure: never penalize or expire models for it.
            # Keep everything already scanned and abort the sweep.
            auth_failed = True
            kept_models.extend(catalog["provider_models"][index:])
            break
        elif outcome == "dead":
            strikes.pop(entry["id"], None)
            expired.append({**entry, "status": "expired", "expired_at": int(time.time()), "reason": "probe_dead"})
        else:
            strikes[entry["id"]] = strikes.get(entry["id"], 0) + 1
            if strikes[entry["id"]] >= config.MAX_STRIKES:
                strikes.pop(entry["id"], None)
                expired.append({**entry, "status": "expired", "expired_at": int(time.time()), "reason": "repeated_failures"})
            else:
                kept_models.append(entry)
    catalog["provider_models"] = kept_models

    kept_keyless = []
    for endpoint in catalog.get("keyless_endpoints", []):
        key = f"keyless:{endpoint['name']}"
        try:
            resp = requests.get(
                endpoint["check_url"],
                headers={"User-Agent": config.USER_AGENT},
                timeout=config.HTTP_TIMEOUT,
            )
            alive = resp.status_code == 200
        except requests.RequestException:
            alive = False
        if alive:
            strikes.pop(key, None)
            endpoint["last_verified"] = int(time.time())
            kept_keyless.append(endpoint)
        else:
            strikes[key] = strikes.get(key, 0) + 1
            if strikes[key] >= config.MAX_STRIKES:
                strikes.pop(key, None)
                expired.append({**endpoint, "status": "expired", "expired_at": int(time.time()), "reason": "endpoint_down"})
            else:
                kept_keyless.append(endpoint)
    catalog["keyless_endpoints"] = kept_keyless

    if auth_failed:
        log.warning("OpenRouter auth failure during reverification; catalog left unexpired")
    elif expired:
        log.info("Lifecycle: %d entries expired", len(expired))
    return catalog, expired


def deals_to_catalog_entries(deals: list[dict]) -> list[dict]:
    return [_entry_from_deal(d) for d in deals if d.get("routable") and d.get("openrouter_id")]