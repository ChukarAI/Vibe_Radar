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
    refresh_openrouter_text,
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
    result = {"outcome": "transient", "supports_tools": None, "measured_limits": {}, "quota": False,
              "latency_ms": None}
    try:
        started = time.time()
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
        result["latency_ms"] = int(round((time.time() - started) * 1000))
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
                refresh_openrouter_text(deal)
            deal["last_verified"] = int(time.time())
            # Carry the probe evidence into the catalog entry: the
            # entry used to stamp last_probe_outcome=ok with
            # probe_ok/probe_total 0/0 and no latency at all, so a
            # brand-new model published success_rate/latency null
            # despite the ok probe that admitted it (live audit
            # 2026-12-21: google/gemma-4-31b-it:free).
            latency = probe.get("latency_ms")
            deal["_probe_latency_ms"] = (
                int(round(latency))
                if isinstance(latency, (int, float))
                and not isinstance(latency, bool) else None)
            verified.append(deal)
        else:
            log.info("Dropping dead deal %s", deal["openrouter_id"])
        index += 1
    return verified, retryable


def _entry_from_deal(deal: dict) -> dict:
    now = int(time.time())
    verified_at = deal.get("last_verified", now)
    latency = deal.get("_probe_latency_ms")
    if not isinstance(latency, int) or isinstance(latency, bool):
        latency = None
    # A routable deal only reaches here after an ok probe
    # (verify_new_deals holds auth/transient, drops dead), so the
    # admitting probe is real evidence: counters start at 1/1 and
    # the measured latency seeds the rolling window, exactly as
    # reverify_catalog records every later ok probe.
    probed_ok = deal.get("_probe_outcome") == "ok"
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
        "last_verified": verified_at,
        "last_probe_at": verified_at,
        "last_probe_outcome": "ok",
        "probe_ok": 1 if probed_ok else 0,
        "probe_total": 1 if probed_ok else 0,
        "latency_ms": latency,
        "latency_measured_at": verified_at if latency is not None else None,
        "latency_samples": [latency] if latency is not None else [],
        "billing": normalize_billing(config.OPENROUTER_FREE_BILLING),
        "tiers": normalize_tiers(deal.get("tiers")),
        "supports_vision": deal.get("supports_vision"),
        "limits": merge_measured_limits(
            config.OPENROUTER_FREE_LIMITS, deal.get("measured_limits")),
    }


def reverify_catalog(catalog: dict, state: dict, api_key, deadline: float | None = None) -> tuple[dict, list[dict]]:
    """Re-probe every catalog entry; return (updated_catalog, expired_entries).

    Multi-key: an `auth` outcome rotates to the next configured key and
    re-probes the same entry; only when all keys fail auth does the sweep
    keep the catalog unexpired, as before.
    """
    expired = []
    strikes = state["strikes"]
    # Strike episode timestamps (additive state): a dispatch burst
    # inside one upstream-saturation episode is not new evidence.
    # The multi-provider runner has required >=1h between strike
    # episodes since 2026-12-19; the OpenRouter reverify path did
    # not, so particle-1 burned 2 of 3 strikes 10 minutes apart
    # during a 429 upstream saturation and expired while still
    # listed (2026-12-24).
    strike_at = state.setdefault("strike_at", {})
    if not isinstance(strike_at, dict):
        strike_at = state["strike_at"] = {}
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
            if outcome == "transient" and probe.get("quota") \
                    and key_idx + 1 < len(keys):
                # Account daily quota is credential-level, exactly as
                # verify_new_deals treats it: try the next key before
                # counting anything against the model.
                log.warning(
                    "OpenRouter key #%d hit daily quota on %s; rotating to key #%d",
                    key_idx + 1, entry["id"], key_idx + 2,
                )
                key_idx += 1
                continue
            break
        if outcome == "transient" and probe.get("quota"):
            # Every key is quota-exhausted: no per-model signal.
            # Keep everything unscanned, no strike, like auth.
            entry["last_probe_at"] = int(time.time())
            entry["last_probe_outcome"] = "transient"
            kept_models.extend(catalog["provider_models"][index:])
            break
        if outcome == "ok":
            strikes.pop(entry["id"], None)
            strike_at.pop(entry["id"], None)
            entry["last_verified"] = int(time.time())
            entry["last_probe_at"] = entry["last_verified"]
            entry["last_probe_outcome"] = "ok"
            entry["probe_ok"] = int(entry.get("probe_ok") or 0) + 1
            entry["probe_total"] = int(entry.get("probe_total") or 0) + 1
            if isinstance(probe.get("latency_ms"), (int, float)):
                entry["latency_ms"] = int(round(probe["latency_ms"]))
                entry["latency_measured_at"] = entry["last_verified"]
                samples = entry.get("latency_samples")
                if not isinstance(samples, list):
                    samples = []
                samples.append(entry["latency_ms"])
                entry["latency_samples"] = samples[-20:]
            if probe["supports_tools"] is not None:
                entry["supports_tools"] = probe["supports_tools"]
                refresh_openrouter_text(entry)
            if probe.get("measured_limits"):
                entry["limits"] = merge_measured_limits(entry.get("limits"), probe["measured_limits"])
            kept_models.append(entry)
        elif outcome == "auth":
            entry["last_probe_at"] = int(time.time())
            entry["last_probe_outcome"] = "auth"
            # Credential-level failure: never penalize or expire models for it.
            # Keep everything already scanned and abort the sweep.
            auth_failed = True
            kept_models.extend(catalog["provider_models"][index:])
            break
        elif outcome == "dead":
            strikes.pop(entry["id"], None)
            strike_at.pop(entry["id"], None)
            expired.append({**entry, "status": "expired", "expired_at": int(time.time()), "reason": "probe_dead"})
        else:
            # Transient: stamp it and count it, same as multi._run_live,
            # so success_rate and health agree across provider kinds.
            now = int(time.time())
            entry["last_probe_at"] = now
            entry["last_probe_outcome"] = "transient"
            entry["probe_total"] = int(entry.get("probe_total") or 0) + 1
            last_strike = strike_at.get(entry["id"])
            if isinstance(last_strike, (int, float)) \
                    and now - int(last_strike) < 3600:
                # Same saturation episode: probe evidence counts,
                # the strike does not advance.
                kept_models.append(entry)
                continue
            strikes[entry["id"]] = strikes.get(entry["id"], 0) + 1
            strike_at[entry["id"]] = now
            if strikes[entry["id"]] >= config.MAX_STRIKES:
                strikes.pop(entry["id"], None)
                strike_at.pop(entry["id"], None)
                expired.append({**entry, "status": "expired", "expired_at": int(time.time()), "reason": "repeated_failures"})
            else:
                kept_models.append(entry)
    catalog["provider_models"] = kept_models

    kept_keyless = []
    for endpoint in catalog.get("keyless_endpoints", []):
        key = f"keyless:{endpoint['name']}"
        any_ok = False
        try:
            resp = requests.get(
                endpoint["check_url"],
                headers={"User-Agent": config.USER_AGENT},
                timeout=config.HTTP_TIMEOUT,
            )
            alive = resp.status_code == 200
            payload = resp.json() if alive else None
        except (requests.RequestException, ValueError):
            alive, payload = False, None
        if alive and endpoint.get("source") != "adapter":
            # Config-seeded endpoint: stated keyless must mean a real
            # keyless chat call answers. Refresh the model list from
            # the check payload when it names models, then chat-probe
            # each one; 429 is alive-but-limited, anything else strikes.
            listed = []
            stated = {}
            if isinstance(payload, list):
                for row in payload:
                    if isinstance(row, dict) and isinstance(row.get("name"), str) \
                            and row.get("tier") in (None, "anonymous"):
                        listed.append(row["name"])
                        # Provider-stated capability flags ride along so
                        # the catalog entry is not stuck at None
                        # (Pollinations states tools/vision per model).
                        meta = {}
                        if isinstance(row.get("tools"), bool):
                            meta["supports_tools"] = row["tools"]
                        if isinstance(row.get("vision"), bool):
                            meta["supports_vision"] = row["vision"]
                        for ctx_key in ("context_length", "context",
                                        "max_context_length",
                                        "input_token_limit"):
                            ctx = row.get(ctx_key)
                            if isinstance(ctx, int) and ctx > 0:
                                meta["context_length"] = ctx
                                break
                        if meta:
                            stated[row["name"]] = meta
                # Shape diagnostics (key names only) so a stated
                # context/tools/vision field we do not parse yet is
                # visible in the sweep log instead of silently lost.
                shape = sorted({k for row in payload
                                if isinstance(row, dict)
                                for k in row if isinstance(k, str)})
                if shape:
                    log.info("keyless %s: payload shape %s",
                             endpoint.get("name"), ",".join(shape))
            if stated:
                endpoint["model_metadata"] = stated
            current = [m if isinstance(m, str) else m.get("id")
                       for m in endpoint.get("models", [])]
            candidates = listed or [m for m in current if isinstance(m, str)]
            kept = []
            for mid in candidates[:5]:
                mkey = f"{key}:{mid}"
                started = time.time()
                try:
                    probe = requests.post(
                        endpoint["base_url"],
                        headers={"User-Agent": config.USER_AGENT,
                                 "Content-Type": "application/json"},
                        json={"model": mid, "max_tokens": 5,
                              "messages": [{"role": "user",
                                            "content": "ping"}]},
                        timeout=config.PROBE_TIMEOUT,
                    )
                    status = probe.status_code
                    _txt = getattr(probe, "text", "")
                    body = _txt[:300].lower() if status and isinstance(_txt, str) else ""
                except requests.RequestException:
                    status, body = 0, ""
                health = endpoint.setdefault("model_health", {})
                # Probe evidence accumulates in model_health (it
                # round-trips through state/seen.json keyless_state,
                # hydrated/harvested by main, never published): the
                # chat probe recorded outcome only, so Pollinations
                # openai-fast published last_probe_outcome=ok with
                # probe counters 0/0, success_rate/latency null
                # forever (2026-12-23 live audit) — the one live
                # keyless route Router could not rank by reliability.
                prior = health.get(mid) if isinstance(
                    health.get(mid), dict) else {}
                probe_ok = int(prior.get("probe_ok") or 0)
                probe_total = int(prior.get("probe_total") or 0) + 1
                samples = [s for s in (prior.get("latency_samples") or [])
                           if isinstance(s, (int, float))
                           and not isinstance(s, bool)]
                now = int(time.time())
                if status == 400 and ("invalid model" in body
                                      or "invalid alias" in body
                                      or "model not found" in body):
                    # Upstream alias mapping is stale (Pollinations
                    # openai-fast -> invalid gpt-6-luna alias, Router
                    # report 2026-12-19): dead now, not after strikes,
                    # so assignment never picks it.
                    health[mid] = {**prior,
                                   "last_probe_at": now,
                                   "last_probe_outcome": "dead",
                                   "http_status": status,
                                   "probe_ok": probe_ok,
                                   "probe_total": probe_total,
                                   "latency_samples": samples}
                    strikes.pop(mkey, None)
                    log.info("Keyless %s model %s invalid upstream alias; removed",
                             endpoint["name"], mid)
                    continue
                record = {
                    **prior,
                    "last_probe_at": now,
                    "last_probe_outcome": "ok" if status in (200, 429) else "transient",
                    "http_status": status,
                    "probe_ok": probe_ok + (1 if status in (200, 429) else 0),
                    "probe_total": probe_total,
                    "latency_samples": samples,
                }
                if status in (200, 429):
                    record["last_ok_at"] = now
                if status == 200:
                    # Only a real completion measures model latency;
                    # a 429 answers fast precisely because no model ran.
                    latency = int(round((time.time() - started) * 1000))
                    record["latency_ms"] = latency
                    record["latency_measured_at"] = now
                    record["latency_samples"] = (samples + [latency])[-20:]
                health[mid] = record
                if status in (200, 429):
                    any_ok = True
                    strikes.pop(mkey, None)
                    kept.append(mid)
                else:
                    strikes[mkey] = strikes.get(mkey, 0) + 1
                    log.info("Keyless %s model %s -> HTTP %s (strike %d)",
                             endpoint["name"], mid, status, strikes[mkey])
                    if strikes[mkey] < config.MAX_STRIKES:
                        kept.append(mid)
                    else:
                        strikes.pop(mkey, None)
                        log.info("Keyless %s model %s removed after %d "
                                 "failed keyless probes",
                                 endpoint["name"], mid, config.MAX_STRIKES)
            endpoint["models"] = kept
            # A live check_url keeps the endpoint as a tombstone even
            # with zero working models: the listed models are re-probed
            # every sweep, so an upstream fix (Pollinations alias)
            # republishes automatically. Expiring the endpoint after
            # strikes made recovery impossible (2026-12-19: Pollinations
            # vanished from the catalog entirely). models=[] advertises
            # nothing, so the tombstone is honest.
            alive = bool(kept) or alive
        if alive:
            strikes.pop(key, None)
            # last_verified means a model actually worked, not just
            # that the model-list check_url answered: the Pollinations
            # tombstone (0 working models, probe dead) carried a
            # fresh last_verified every sweep (2026-12-22 audit).
            # Non-empty models is not proof either: a model inside
            # its strike grace stays published after a transient
            # probe, and Pollinations openai-fast (probe transient,
            # 0 ok ever) published a fresh last_verified on
            # 2026-12-23. Only an ok probe this sweep stamps it.
            if endpoint.get("models") and any_ok:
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


# ---------------------------------------------------------------------------
# Round A: Trust Tiers + Gateway Identity Check.
#
# Some gateways serve a cheaper model behind an advertised model name
# (model substitution). Tier A sources are first-party/proven: a passing
# liveness probe is enough (identity = "verified"). Tier B/C gateways get
# the identity sub-stage below. Policy is strict: a "suspect" verdict only
# demotes + badges an entry — it NEVER deletes it.
# ---------------------------------------------------------------------------


def tier_for(provider_id: str) -> str:
    return config.TRUST_TIERS.get(provider_id, "B")


def _strip_free_marker(model_id: str) -> str:
    out = model_id.strip()
    for suffix in (":free", "-free"):
        if out.endswith(suffix):
            out = out[: -len(suffix)]
    return out


def identity_phase1(probe: dict, requested_id: str) -> tuple[str, str | None]:
    """Zero-extra-request identity check, run on every gateway probe.

    Uses only what the liveness probe already returned: the echoed model
    field. An echo naming a DIFFERENT base model is the classic
    substitution signature. Latency is recorded by the probe but never
    flags on its own (fast relays exist); price sanity is enforced at
    discovery time by the adapters' $0 markers.
    """
    if probe.get("outcome") != "ok":
        return "unknown", None
    # Auto-routers (kilo-auto/free, auto:free, stealth routers) echo
    # whichever model they routed to BY DESIGN — the echo carries no
    # identity signal for them, so it can neither verify nor incriminate.
    if any("auto" in segment for segment in requested_id.lower().split("/")):
        return "unknown", None
    echoed = probe.get("echoed_model")
    if not echoed:
        return "unknown", None
    req = _strip_free_marker(requested_id)
    got = _strip_free_marker(echoed)
    if got == req:
        return "verified", None
    # Routing-prefix differences are normal (upstream canonical ids); the
    # base model segment is what must match.
    if got.split("/")[-1] == req.split("/")[-1]:
        return "verified", None
    return "suspect", f"echoed model '{echoed}' != requested '{requested_id}'"


_CANARY_SETS = [
    [
        ("What is 17 + 25? Answer with just the number.", "42"),
        ("Which planet is known as the Red Planet? Answer with one word.", "mars"),
        ("In one sentence, explain why the sky is blue.", None),
    ],
    [
        ("What is 8 * 7? Answer with just the number.", "56"),
        ("What is the chemical symbol for gold? Answer with just the symbol.", "au"),
        ("In one sentence, explain why the sky is blue.", None),
    ],
    [
        ("What is 100 - 37? Answer with just the number.", "63"),
        ("Which gas do plants absorb for photosynthesis? Answer with one word.", "carbon"),
        ("In one sentence, explain why the sky is blue.", None),
    ],
]

# Bounded needle test: ~16K chars of haystack (~4K tokens) — far below any
# TPM/quota danger zone, only ever run for models CLAIMING >= 128K context.
NEEDLE_MAX_CHARS = 16000
_NEEDLE_PASSCODE = "ZEBRA-417"


def _needle_prompt() -> str:
    sentence = "The quick brown fox jumps over the lazy dog near the river bank. "
    repeats = max(1, (NEEDLE_MAX_CHARS - 400) // len(sentence))
    haystack = sentence * (repeats // 2)
    haystack += f"Important note: the secret passcode is {_NEEDLE_PASSCODE}. "
    haystack += sentence * (repeats - repeats // 2)
    return (
        haystack[:NEEDLE_MAX_CHARS]
        + "\n\nQuestion: what is the secret passcode mentioned above? Answer with just the passcode."
    )


def identity_phase2(adapter, model_id: str, context_length: int):
    """Lightweight active identity check (onboarding + weekly cadence).

    Three tiny rotating canary prompts with checkable answers, a
    prompt_tokens sanity band, and — only for >=128K context claims — a
    bounded needle test. Inconclusive runs (auth/transient upstream) keep
    "unknown"; a SKIPPED context check never marks a model suspect.
    Returns (identity, identity_notes, evidence) where evidence counts
    the real chat calls made (attempts/ok/outcomes) so the caller can
    fold them into model/provider health: these are real probes, and
    discarding them left a carried model whose discovery had died
    (TokenRouter, dead /models key) publishing last_verified 8.9d old
    with no health stamp at all while identity attempts ran daily
    (live audit 2026-12-21).
    """
    evidence = {"attempts": 0, "ok": 0, "outcomes": []}
    chat_once = getattr(adapter, "chat_once", None)
    if chat_once is None:
        return "unknown", None, evidence
    week = int(time.time() // config.IDENTITY_RECHECK_SECS)
    canaries = _CANARY_SETS[week % len(_CANARY_SETS)]
    notes: list[str] = []
    failures = 0
    conclusive = 0
    for prompt, expected in canaries:
        outcome, text, prompt_tokens, echoed = chat_once(model_id, prompt, max_tokens=64)
        evidence["attempts"] += 1
        evidence["outcomes"].append(outcome)
        if outcome != "ok":
            continue  # inconclusive call; says nothing about identity
        evidence["ok"] += 1
        conclusive += 1
        if echoed:
            status, note = identity_phase1(
                {"outcome": "ok", "echoed_model": echoed}, model_id
            )
            if status == "suspect":
                failures += 1
                notes.append(note or "echo mismatch during canary")
        if prompt_tokens is not None:
            rough = max(1, len(prompt) // 4)
            if prompt_tokens < max(1, rough // 4) or prompt_tokens > rough * 6 + 50:
                failures += 1
                notes.append(f"prompt_tokens {prompt_tokens} implausible for probe prompt")
        if expected and expected not in (text or "").lower():
            failures += 1
            notes.append(f"canary answer missing '{expected}'")
    if context_length and context_length >= 128000:
        outcome, text, _tokens, _echoed = chat_once(
            model_id, _needle_prompt(), max_tokens=32
        )
        evidence["attempts"] += 1
        evidence["outcomes"].append(outcome)
        if outcome == "ok":
            evidence["ok"] += 1
            conclusive += 1
            if _NEEDLE_PASSCODE not in (text or ""):
                failures += 1
                notes.append("needle test failed for claimed >=128K context")
        else:
            notes.append("context check skipped (upstream error); not penalized")
    if failures:
        # One note per distinct failure: the same echo mismatch on all
        # three canaries is one fact, not three sentences.
        return "suspect", "; ".join(dict.fromkeys(notes))[:300], evidence
    if conclusive:
        return "verified", None, evidence
    return "unknown", None, evidence