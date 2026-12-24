"""Multi-provider runner (Round A): discovery -> governed probing ->
providers_catalog[] maintenance.

Design rules (Neon's Round A order):
- provider_models[] / providers[] / daily_free_chain[] stay OpenRouter-only
  (Vibe Router compatibility). Everything else lives in providers_catalog[].
- Every provider is non-fatal: any adapter failure degrades to "keep the
  previous catalog entry untouched".
- First discovery per provider is a SILENT baseline: the discovered set is
  snapshotted into a pending queue and drained at most
  MAX_NEW_PROBES_PER_PROVIDER probes per sweep.
- Identity: Tier A = verified on liveness; Tier B/C gateways get the
  verifier's Phase 1 on every probe and Phase 2 on a weekly cadence,
  capped across all gateways. Suspect demotes + badges, never deletes.
"""
import logging
import time

from . import config
from .adapters.base import (
    PROBE_CANARY,
    PROBE_CATALOG_ONLY,
    PROBE_PROMO_WATCH,
    non_chat_family,
    role_hint,
)
from .adapters.registry import build_adapters
from .extractor import (
    default_limits,
    merge_measured_limits,
    normalize_billing,
    normalize_limits,
    normalize_tiers,
)
from .model_identity import canonical_model_id
from .verifier import identity_phase1, identity_phase2, tier_for

log = logging.getLogger(__name__)

_STRIKE_TTL_SECS = 7 * 86400
# Strikes count failure EPISODES, not sweeps: a burst of manual
# dispatches must not expire a model in minutes (OrcaRouter 2026-12-19:
# three dispatched sweeps inside ~15 min struck out both -free models
# and the provider flapped 2 -> 0 published). Scheduled sweeps are 3h
# apart, so a 1h floor only absorbs bursts.
_STRIKE_MIN_GAP_SECS = 3600
# A model that probed dead (404, or a keyless 401/402 gate) stays out of
# the new-model drain for this long. Without dead-memory it re-enters via
# new_ids every sweep and, sorted first, starves the drain cap forever
# (LLM7, 2026-12-16: 87 gated models queued ahead of the 4 free ones).
_DEAD_TTL_SECS = 48 * 3600
# Consecutive sweeps one model may auth-block a keyed provider before it
# is treated as per-model dead and probing continues past it.
_AUTH_HOLD_LIMIT = 3
# A provider whose discovery has not succeeded for this long stops
# advertising its old models: entry stays, models clear, status goes
# "stale" (2026-12-16 audit: TokenRouter key died 12-12, catalog kept
# claiming live_probed with last_verified 100h old).
_STALE_AFTER_SECS = 7 * 86400


def _apply_freshness(entry: dict, discovery_ok: bool, now: int) -> None:
    """Stamp last_discovery_at on successful discovery; expire stale entries.

    discovery_ok means exactly one thing: the primary catalog fetch
    answered 200 this run (adapter.discovery_fetch_ok). A non-empty
    discover() result is NOT discovery success — fixed-set adapters
    (Atria/AIMLAPI/Typhoon/SEA-LION/Z.ai/Gemini) return their hardcoded
    set whether or not /models answered, so keying freshness on
    bool(discovered) stamped Atria fresh every sweep while its whole
    API answered 410 Gone and upstream_listed stayed None (live audit
    2026-12-24: discovery age 46s on a dead provider, stale expiry
    could never fire). Healthy-but-empty providers (Novita, TokenRa,
    Airforce all-major-outage) still stamp fresh via the 200 fetch,
    and a dead key (TokenRouter /models 401) still ages and expires.

    Expiry additionally requires no fresh ok-probe evidence: if the
    catalog endpoint dies but chat probes keep answering (Z.ai flash
    ids are unlisted yet live), clearing probe-verified models on
    discovery age alone would kill a working route. The discovery
    stamp still ages honestly; only the clear waits for both signals
    to go quiet for _STALE_AFTER_SECS.
    Entries predating the field initialize to now (migration) so nothing
    instantly stales on the first sweep after this ships.
    """
    last = entry.get("last_discovery_at")
    if not isinstance(last, (int, float)):
        entry["last_discovery_at"] = now
        last = now
    if discovery_ok:
        entry["last_discovery_at"] = now
        return
    if now - int(last) <= _STALE_AFTER_SECS:
        return
    # Zero models is not an exemption: once stale expiry cleared the
    # models, the runners re-stamped live_probed every sweep and this
    # early return meant stale could never re-apply (TokenRouter:
    # discovery 8.1d old, last ok probe 12.3d old, still live_probed,
    # 2026-12-24 live audit). The status must keep saying stale until
    # discovery or an ok probe actually recovers.
    ok_evidence = [entry.get("last_probe_ok_at")]
    ok_evidence += [m.get("last_verified") for m in entry.get("models") or []
                    if isinstance(m, dict)]
    fresh_ok = [int(t) for t in ok_evidence
                if isinstance(t, (int, float))
                and not isinstance(t, bool)
                and now - int(t) <= _STALE_AFTER_SECS]
    if fresh_ok:
        log.info(
            "%s: discovery stale >7d but ok probe %ds ago; keeping %d models",
            entry.get("provider_id"), now - max(fresh_ok),
            len(entry["models"]),
        )
        return
    log.warning(
        "%s: no successful discovery or ok probe for >7d; "
        "clearing %d stale models",
        entry.get("provider_id"), len(entry["models"]),
    )
    entry["models"] = []
    entry["verification_status"] = "stale"


def _has_ok_evidence(entry: dict) -> bool:
    """Any recorded ok probe, provider stamp or per-model."""
    if isinstance(entry.get("last_probe_ok_at"), int) \
            and not isinstance(entry.get("last_probe_ok_at"), bool):
        return True
    return any(
        (m.get("probe_ok") or 0) > 0
        or m.get("last_probe_outcome") == "ok"
        or m.get("last_verified")
        for m in entry.get("models") or [] if isinstance(m, dict))


def _downgrade_unproven_live(entry: dict) -> None:
    """live_probed means a model answered a real probe (README).

    A provider with zero ok evidence ever is a catalog listing,
    however many models it publishes and however its probes ended:
    auth (Cerebras 402 / Dahl invalid key, 2026-12-23), account_gated
    (OrcaRouter), not_free (B.AI), or never probed at all (Novita,
    healthy-but-empty). Zero-model providers used to keep live_probed
    on the theory that the stamp carries the reason, but consumers
    reading verification_status alone got "models answered" for 5
    providers where none ever had (2026-12-24 live audit). The stamp
    still carries the reason; the status stops claiming the success.
    Stale is untouched: it is the stronger, fresher verdict."""
    if entry.get("verification_status") == "live_probed" \
            and not _has_ok_evidence(entry):
        entry["verification_status"] = "catalog_listed"


def _stamp_delisted_since(entry: dict, discovered: list[dict],
                          now: int) -> None:
    """Stamp when a fixed-set model was first observed delisted.

    upstream_listed=False alone cannot tell a one-sweep glitch from
    a model delisted for a week: live 2026-12-24, typhoon
    typhoon-v2.1-12b-instruct (catalog_listed, never probed, no key)
    and SEA-LION Llama-SEA-LION-v3.5-70B-R (auth on every probe)
    published truly_free with upstream_listed=False and no age on
    the delisting, while discovery succeeding every sweep kept
    last_discovery_at fresh so no expiry could ever fire — and the
    portal rendered both exactly like listed models. Z.ai flash ids
    are the counter-case (unlisted yet probe-verified alive), so
    delisting never deletes here; the stamp only makes its age
    visible evidence for the consumer and for the removal decision.
    A fresh True clears it; an unknown (None) sweep keeps the last
    verdict and its stamp; entries predating the stamp initialize
    to now (first sweep that observed them delisted under it).
    """
    discovered_by_id = {
        m["id"]: m for m in discovered
        if isinstance(m, dict) and isinstance(m.get("id"), str)}
    for model in entry.get("models", []):
        if not isinstance(model, dict):
            continue
        fresh = discovered_by_id.get(model.get("id"), {})
        listed = fresh.get("upstream_listed")
        if not isinstance(listed, bool):
            listed = model.get("upstream_listed")
        if listed is True:
            model["upstream_listed"] = True
            model["upstream_delisted_since"] = None
        elif listed is False:
            model["upstream_listed"] = False
            since = model.get("upstream_delisted_since")
            if not isinstance(since, int) or isinstance(since, bool) \
                    or since <= 0:
                model["upstream_delisted_since"] = now
        else:
            model["upstream_listed"] = None
            model["upstream_delisted_since"] = None


def _pstate(state: dict, provider_id: str) -> dict:
    providers_state = state.setdefault("providers_state", {})
    raw = providers_state.get(provider_id)
    if not isinstance(raw, dict):
        raw = {}
    pending = raw.get("pending")
    raw["pending"] = sorted({m for m in pending if isinstance(m, str)}) if isinstance(pending, list) else []
    strikes = raw.get("strikes")
    raw["strikes"] = strikes if isinstance(strikes, dict) else {}
    dead = raw.get("dead")
    raw["dead"] = {
        m: at for m, at in dead.items()
        if isinstance(m, str) and isinstance(at, (int, float))
    } if isinstance(dead, dict) else {}
    auth_holds = raw.get("auth_holds")
    raw["auth_holds"] = {
        m: n for m, n in auth_holds.items()
        if isinstance(m, str) and isinstance(n, int)
    } if isinstance(auth_holds, dict) else {}
    for flag in ("snapshot_taken", "baseline_done"):
        if not isinstance(raw.get(flag), bool):
            raw[flag] = False
    if not isinstance(raw.get("last_canary_at"), (int, float)):
        raw["last_canary_at"] = 0
    # Canary rotation cursor: spread the daily stamp/latency across the
    # fixed set instead of re-stamping the same model forever.
    if not isinstance(raw.get("canary_cursor"), int):
        raw["canary_cursor"] = 0
    # Promo-watch cursor: rotating slice of candidates, one slice per day.
    if not isinstance(raw.get("last_promo_at"), (int, float)):
        raw["last_promo_at"] = 0
    if not isinstance(raw.get("promo_cursor"), int):
        raw["promo_cursor"] = 0
    providers_state[provider_id] = raw
    return raw


def _strike(pstate: dict, model_id: str, now: int) -> int:
    record = pstate["strikes"].get(model_id)
    count = record[0] if isinstance(record, list) and record else 0
    if not isinstance(count, int):
        count = 0
    last_at = record[1] if isinstance(record, list) and len(record) == 2 else None
    if count and isinstance(last_at, (int, float)) \
            and now - int(last_at) < _STRIKE_MIN_GAP_SECS:
        return count  # same episode; a dispatch burst is not new evidence
    count += 1
    pstate["strikes"][model_id] = [count, now]
    return count


def _strike_blocks(pstate: dict, model_id: str, now: int) -> bool:
    record = pstate["strikes"].get(model_id)
    if isinstance(record, list) and len(record) == 2:
        count, at = record
        return (
            isinstance(count, int) and count >= config.MAX_STRIKES
            and isinstance(at, (int, float)) and now - at < _STRIKE_TTL_SECS
        )
    return False


def _model_entry(spec, model: dict, now: int) -> dict:
    return {
        "id": model["id"],
        "canonical_id": canonical_model_id(model["id"]),
        "context_length": model.get("context_length", 0),
        "supports_tools": model.get("supports_tools"),
        "supports_vision": model.get("supports_vision"),
        # Fixed-set upstream presence (True/False when /models was
        # fetched, None when unknown); non-fixed models stay None.
        "upstream_listed": model.get("upstream_listed")
        if isinstance(model.get("upstream_listed"), bool) else None,
        # First sweep that observed the fixed id delisted upstream
        # (stamped by _stamp_delisted_since, which owns the clock;
        # a fresh entry alone cannot know whether this sweep is the
        # first delisted one or the fiftieth).
        "upstream_delisted_since": None,
        "role_hint": role_hint(model["id"], model.get("supports_vision")),
        "category": config.CATEGORY_LLM_API,
        "billing": normalize_billing(spec.default_billing),
        "tiers": normalize_tiers(spec.default_tiers),
        "limits": normalize_limits(
            spec.model_limits.get(model["id"], spec.default_limits)),
        "identity": "unknown",
        "identity_checked_at": None,
        "identity_attempted_at": None,
        # Last CONCLUSIVE Phase 2 (canary) run. Phase 1 stamps
        # identity_checked_at on every ok probe, so checked_at can
        # never drive the Phase 2 weekly cadence (live audit
        # 2026-12-23: 28 Tier B verified models had never had a
        # Phase 2 run because the echo check kept checked_at fresh).
        "identity_phase2_at": None,
        "identity_notes": None,
        "added_at": now,
        "last_verified": None,
        "latency_ms": None,
        "latency_measured_at": None,
        "latency_samples": [],
        "probe_ok": 0,
        "probe_total": 0,
        # Upstream health (Assembly ask 2026-12-19): last probe attempt
        # and its outcome, so Router can avoid assigning a dead model
        # instead of learning from a failed completion.
        "last_probe_at": None,
        "last_probe_outcome": None,
    }


def _apply_probe_identity(entry: dict, spec, probe: dict, now: int) -> None:
    """Fold a fresh ok probe into an entry's identity fields."""
    if spec.trust_tier == "A":
        entry["identity"] = "verified"
        entry["identity_checked_at"] = now
        entry["identity_notes"] = None
        return
    status, notes = identity_phase1(probe, entry["id"])
    if status == "suspect":
        entry["identity"] = "suspect"
        entry["identity_checked_at"] = now
        entry["identity_notes"] = notes
    elif status == "verified":
        # An echo match is weaker evidence than a conclusive Phase 2
        # suspect verdict (canary answers / needle / token band): a
        # substituting gateway can echo the requested name while
        # serving a cheaper model. Phase 1 must not clear a Phase 2
        # suspect inside its recheck window; the daily anomaly
        # recheck decides, not the next liveness probe.
        phase2_at = entry.get("identity_phase2_at")
        if entry.get("identity") == "suspect" and isinstance(
                phase2_at, (int, float)) and \
                now - int(phase2_at) < config.IDENTITY_RECHECK_SECS:
            return
        entry["identity"] = "verified"
        entry["identity_checked_at"] = now
        entry["identity_notes"] = None
    # "unknown": keep whatever we already knew.


def _refresh_from_probe(entry: dict, spec, probe: dict, now: int) -> None:
    entry["last_verified"] = now
    entry["last_probe_at"] = now
    entry["last_probe_outcome"] = "ok"
    entry["probe_ok"] = int(entry.get("probe_ok") or 0) + 1
    entry["probe_total"] = int(entry.get("probe_total") or 0) + 1
    if isinstance(probe.get("latency_ms"), (int, float)):
        entry["latency_ms"] = int(round(probe["latency_ms"]))
        entry["latency_measured_at"] = now
        samples = entry.get("latency_samples")
        if not isinstance(samples, list):
            samples = []
        samples.append(entry["latency_ms"])
        entry["latency_samples"] = samples[-20:]
    if probe.get("supports_tools") is not None:
        entry["supports_tools"] = probe["supports_tools"]
    if probe.get("measured_limits"):
        entry["limits"] = merge_measured_limits(entry.get("limits"), probe["measured_limits"])
    _apply_probe_identity(entry, spec, probe, now)


def _provider_skeleton(spec, base_url: str) -> dict:
    return {
        "provider_id": spec.provider_id,
        "name": spec.name,
        "base_url": base_url,
        "trust_tier": spec.trust_tier,
        "access_section": spec.access_section,
        "requires_key": spec.requires_key,
        "claim_url": spec.claim_url,
        "category": config.CATEGORY_LLM_API,
        "wire_format": spec.wire_format,
        "verification_status": "catalog_listed",
        "last_probe_at": None,
        "last_probe_outcome": None,
        "last_probe_ok_at": None,
        "models": [],
    }


def _carry_stated(fresh: dict, old: dict | None) -> None:
    """Fresh stated metadata wins; the previous stated value is only a
    fallback for sweeps where the payload states nothing (a catalog sync
    must not blank context/tools/vision it already knew)."""
    if not old:
        return
    if not fresh.get("context_length") and old.get("context_length"):
        fresh["context_length"] = old["context_length"]
    for field in ("supports_tools", "supports_vision", "upstream_listed"):
        if fresh.get(field) is None and old.get(field) is not None:
            fresh[field] = old[field]
    # The delisted-since stamp is evidence with its own age: a
    # catalog-only/canary rebuild must carry the first-observed
    # timestamp, never restart the delisting clock every sweep.
    if fresh.get("upstream_listed") is True:
        fresh["upstream_delisted_since"] = None
    elif isinstance(old.get("upstream_delisted_since"), int) \
            and not isinstance(old.get("upstream_delisted_since"), bool):
        fresh["upstream_delisted_since"] = old["upstream_delisted_since"]
    # Last known probe health survives a catalog-only sync (timestamped,
    # so staleness is visible rather than blanked). Identity and
    # last_verified are the same kind of evidence: a rebuild that did
    # not probe this model must carry the old verdict with its old
    # timestamp, never blank it and never refresh it (the canary
    # rebuild stamped every discovered model verified/now while
    # probing one — cloudflare 21 + gemini 3 models published
    # last_verified fresh with no probe stamp at all, 2026-12-21
    # live audit).
    for field in ("last_probe_at", "last_probe_outcome", "latency_ms",
                  "latency_measured_at", "last_verified",
                  "identity_checked_at", "identity_attempted_at",
                  "identity_phase2_at", "identity_notes"):
        if fresh.get(field) is None and old.get(field) is not None:
            fresh[field] = old[field]
    if fresh.get("identity") in (None, "unknown") \
            and old.get("identity") in ("verified", "suspect"):
        fresh["identity"] = old["identity"]
    if not fresh.get("latency_samples") and old.get("latency_samples"):
        fresh["latency_samples"] = list(old["latency_samples"])
    if not fresh.get("probe_total") and old.get("probe_total"):
        fresh["probe_ok"] = old.get("probe_ok") or 0
        fresh["probe_total"] = old["probe_total"]
    if fresh.get("last_probe_at") is None:
        # Pre-stamp entries: every recorded probe ok means last_verified
        # was the last probe; mixed counters leave the stamp null.
        total = int(old.get("probe_total") or 0)
        if total > 0 and int(old.get("probe_ok") or 0) == total \
                and isinstance(old.get("last_verified"), int):
            fresh["last_probe_at"] = old["last_verified"]
            fresh["last_probe_outcome"] = "ok"


def _run_catalog_only(adapter, entry: dict, discovered: list[dict], now: int) -> None:
    """Offer sync: replace the model list with the fresh public catalog.

    Never probes. A failed fetch keeps the previous list untouched,
    but a primary fetch that answered 200 with zero free rows is the
    provider's authoritative empty list, not a failure: the offer
    ended and the carried models leave (Empero, 2026-12-24 audit:
    /v1/models answered 200 with 5 rows and no free chat model, yet
    the catalog kept publishing a truly_free model added 2026-12-21
    with a fresh discovery stamp every sweep, so stale expiry could
    never fire either). discovery_fetch_ok is exactly that signal.
    """
    entry["verification_status"] = "catalog_listed"
    if not discovered:
        if adapter.discovery_fetch_ok and entry.get("models"):
            log.info(
                "%s: catalog fetch ok with zero free models; "
                "clearing %d carried models",
                adapter.spec.provider_id, len(entry["models"]),
            )
            entry["models"] = []
        return
    existing = {m["id"]: m for m in entry.get("models", [])}
    models = []
    for model in discovered:
        old = existing.get(model["id"])
        fresh = _model_entry(adapter.spec, model, old["added_at"] if old else now)
        fresh["identity"] = "unknown"
        fresh["last_verified"] = None
        _carry_stated(fresh, old)
        models.append(fresh)
    entry["models"] = sorted(models, key=lambda m: m["id"])


def _run_canary(adapter, entry: dict, pstate: dict, discovered: list[dict], now: int) -> None:
    """Neuron-budgeted providers: probe <= canary_limit models per 24h;
    the whole discovered catalog rides on a healthy canary."""
    spec = adapter.spec
    # Stated metadata refreshes every sweep; it must not wait out the
    # 24h canary cadence (Cloudflare context/vision stayed 0/None after
    # the stated harvest landed because the canary was not due,
    # 2026-12-18 — same class as the Requesty fix in _run_live).
    if discovered or adapter.discovery_fetch_ok:
        by_id = {m["id"]: m for m in discovered}
        for model_entry in entry.get("models", []):
            if model_entry["id"] in by_id:
                _refresh_stated_from_discovery(
                    model_entry, by_id[model_entry["id"]])
        # Discovery is the provider's authoritative list: models it no
        # longer lists (delisted, reclassified non-chat, workers-paid)
        # leave now, not at the next 24h canary rebuild (Cloudflare
        # kept publishing 38 incl. embedding/STT models after discovery
        # dropped to 23 chat, 2026-12-19). An empty list prunes too
        # when the primary fetch answered 200 (authoritative empty,
        # Empero 2026-12-24); only a failed fetch prunes nothing.
        kept = [m for m in entry.get("models", []) if m["id"] in by_id]
        if len(kept) != len(entry.get("models", [])):
            log.info("%s: pruned %d models no longer discovered",
                     spec.provider_id,
                     len(entry.get("models", [])) - len(kept))
            entry["models"] = kept
    due = (
        now - int(pstate.get("last_canary_at") or 0) >= spec.reverify_interval_secs
        or not entry.get("models")
    )
    if not due or not discovered:
        return
    by_id = {m["id"]: m for m in discovered}
    preferred = [mid for mid in by_id if "mistral-7b-instruct" in mid]
    if preferred:
        # Cloudflare: the cheap known canary stays first (neuron budget);
        # rotation would spend the budget on 70B/120B models.
        canary_ids = (preferred + sorted(by_id))[: spec.canary_limit]
    else:
        # Fixed sets (Gemini): rotate the daily canary so stamp/latency
        # coverage spreads across the set instead of re-stamping the
        # alphabetically-first model forever (health was 0/5 because
        # canary probes recorded no latency/counters at all).
        ordered = sorted(by_id)
        cursor = int(pstate.get("canary_cursor") or 0) % len(ordered)
        rotated = ordered[cursor:] + ordered[:cursor]
        canary_ids = rotated[: spec.canary_limit]
        pstate["canary_cursor"] = cursor + 1
    attempts: list[tuple[str, dict]] = []
    healthy_probe = None
    for mid in canary_ids:
        probe = adapter.probe(mid)
        _stamp_provider_probe(entry, adapter, probe, now)
        if probe["outcome"] == "auth":
            log.warning("%s: canary auth failure; keeping previous entry",
                        spec.provider_id)
            return  # do not burn the 24h cadence on a credential problem
        attempts.append((mid, probe))
        if probe["outcome"] == "ok":
            healthy_probe = (mid, probe)
            break
    if attempts:
        pstate["last_canary_at"] = now

    def apply_attempts(models_by_id: dict) -> None:
        """Fold canary probes into per-model health: the ok model gets
        latency/counters via _refresh_from_probe, failed attempts stamp
        transient/dead and count against success_rate. Models not
        probed keep their carried stamp — no claimed ok they never had."""
        for mid, probe in attempts:
            model_entry = models_by_id.get(mid)
            if model_entry is None:
                continue
            if probe["outcome"] == "ok":
                _refresh_from_probe(model_entry, spec, probe, now)
            else:
                model_entry["last_probe_at"] = now
                model_entry["last_probe_outcome"] = (
                    "dead" if probe["outcome"] == "dead" else "transient")
                model_entry["probe_total"] = (
                    int(model_entry.get("probe_total") or 0) + 1)

    if healthy_probe is None:
        log.info("%s: canaries unhealthy; keeping previous entry",
                 spec.provider_id)
        apply_attempts({m["id"]: m for m in entry.get("models", [])})
        return
    entry["verification_status"] = "live_probed"
    existing = {m["id"]: m for m in entry.get("models", [])}
    models = []
    for model in discovered:
        old = existing.get(model["id"])
        fresh = _model_entry(spec, model, old["added_at"] if old else now)
        # A healthy canary proves the PROVIDER answers, so the whole
        # discovered catalog publishes — but per-model identity and
        # last_verified are probe evidence for that model only. The
        # rebuild used to stamp every model verified/now (cloudflare
        # 21 + gemini 3 unprobed models claimed a fresh verification
        # with probe counters 0/0, 2026-12-21 live audit, against the
        # README contract that never-probed models keep null/0).
        # Unprobed models carry their old verdict/timestamp via
        # _carry_stated (new ones stay unknown/null); apply_attempts
        # stamps the model that actually answered.
        _carry_stated(fresh, old)
        models.append(fresh)
    apply_attempts({m["id"]: m for m in models})
    entry["models"] = sorted(models, key=lambda m: m["id"])


def _effective_outcome(adapter, probe: dict) -> str:
    """Keyless probing has no credential that could fail: an `auth`
    response there is a per-model gate (e.g. LLM7's token-only models),
    not a provider-wide credential failure. Treat it as dead for that
    model only so one gated model cannot hold the whole provider."""
    outcome = probe["outcome"]
    if outcome == "auth" and not getattr(adapter, "keys", None):
        return "dead"
    return outcome


_ACCOUNT_GATE_MARKERS = (
    "not available to this account",
    "link a github",
)


def _account_gated(probe: dict) -> bool:
    """True when the provider gated the ACCOUNT, not the model
    (OrcaRouter 2026-12-19: 429 free_rate_limited, "Free models are
    not available to this account yet. They require the workspace
    owner to link a GitHub account..."). Striking that as transient
    model failure would strike-block the models for up to 7 days even
    after the owner fixes the account, so gated probes keep the model
    pending/published with no strike and no success-rate hit."""
    detail = probe.get("detail")
    return isinstance(detail, str) and any(
        marker in detail.lower() for marker in _ACCOUNT_GATE_MARKERS)


def _auth_block(pstate: dict, model_id: str, now: int) -> bool:
    """Record a keyed-provider auth outcome for one model.

    Returns True while the provider should hold (credential may be bad).
    After _AUTH_HOLD_LIMIT consecutive sweeps auth-blocking on the same
    model, that model is treated as per-model dead (dead-memory, 48h TTL)
    and False is returned so probing continues past it — one plan-gated
    model must not freeze the whole provider forever (2026-12-16 audit;
    the keyed-provider twin of the LLM7 starvation)."""
    holds = pstate.setdefault("auth_holds", {})
    count = holds.get(model_id, 0) + 1
    if count >= _AUTH_HOLD_LIMIT:
        holds.pop(model_id, None)
        pstate.setdefault("dead", {})[model_id] = now
        return False
    holds[model_id] = count
    return True


def _stamp_provider_probe(entry: dict, adapter, probe: dict,
                          now: int, has_published: bool | None = None) -> None:
    """Record one real probe attempt on the provider entry.

    Per-model stamps cannot carry this alone: canary providers stamp
    1 of 22 models, account-gated models stay pending unpublished
    (OrcaRouter), promo-watch not_free answers publish nothing, and a
    dead model is removed with its stamp. The provider stamp is the
    freshness a consumer reads without scanning every model; it
    round-trips through the written catalog, so a sweep with no probe
    (canary not due, reverify not due) keeps the honest older stamp.

    The stamp answers "is this provider answering", so a single
    failed probe does not overwrite fresh ok evidence while
    published models exist: failures are per-model events and the
    per-model stamps carry them. The drain runs after reverify, so
    one dead/auth pending model used to publish the provider as
    dead/auth with every published model ok (nvidia, nararouter,
    tokenharbor, 2026-12-21 live audit); a delisted fixed id
    authing every sweep beside its ok sibling did the same
    (SEA-LION). Failures stamp when nothing is published (that
    stamp is then the only evidence the provider was probed at
    all: OrcaRouter account_gated, B.AI auth/not_free,
    Pollinations dead) or when ok evidence is stale (>=24h, the
    default reverify interval: a provider that stopped answering
    flips to the failure outcome once its last ok ages out).
    """
    if _account_gated(probe):
        outcome = "account_gated"
    else:
        outcome = _effective_outcome(adapter, probe)
    if outcome not in ("ok", "transient", "auth", "dead",
                       "account_gated", "not_free"):
        outcome = "transient"
    if outcome != "ok":
        if has_published is None:
            has_published = bool(entry.get("models"))
        ok_at = entry.get("last_probe_ok_at")
        if has_published and isinstance(ok_at, int) \
                and now - ok_at < 86400:
            return
    entry["last_probe_at"] = now
    entry["last_probe_outcome"] = outcome
    if outcome == "ok":
        entry["last_probe_ok_at"] = now
    elif not isinstance(entry.get("last_probe_ok_at"), int):
        entry["last_probe_ok_at"] = None


def _fold_identity_evidence(entry: dict, adapter, model_entry: dict,
                            evidence: dict, now: int) -> None:
    """Fold identity canary chat calls into model/provider health.

    They are real probes: a conclusive run proves the model answered
    now (stamp ok + last_verified + counters), an all-failed run is
    the freshest failure evidence there is. Without this, a carried
    model whose discovery died (TokenRouter: /models 401, chat
    identity attempts daily) published last_verified 8.9d old, health
    stamp null, provider stamp ok@214h — while every attempt's
    outcome was silently discarded (live audit 2026-12-21). Counter
    semantics mirror reverify: ok/transient calls count toward
    success_rate; auth/dead are credential/upstream events, stamped
    but not counted as model unreliability. No latency is claimed:
    chat_once does not measure it for these calls.
    """
    attempts = int(evidence.get("attempts") or 0)
    if not attempts:
        return
    ok = int(evidence.get("ok") or 0)
    if ok:
        model_entry["last_verified"] = now
        model_entry["last_probe_at"] = now
        model_entry["last_probe_outcome"] = "ok"
        model_entry["probe_ok"] = int(model_entry.get("probe_ok") or 0) + ok
        model_entry["probe_total"] = (
            int(model_entry.get("probe_total") or 0) + attempts)
        _stamp_provider_probe(entry, adapter, {"outcome": "ok"}, now)
        return
    outcomes = set(evidence.get("outcomes") or [])
    outcome = outcomes.pop() if len(outcomes) == 1 else "transient"
    if outcome not in ("auth", "dead", "transient"):
        outcome = "transient"
    model_entry["last_probe_at"] = now
    model_entry["last_probe_outcome"] = outcome
    if outcome == "transient":
        model_entry["probe_total"] = (
            int(model_entry.get("probe_total") or 0) + attempts)
    _stamp_provider_probe(entry, adapter, {"outcome": outcome}, now)


def _identity_candidates(entry: dict, now: int) -> list:
    """Models due a Phase 2 identity check this sweep.

    Due-ness keys on the last conclusive Phase 2 run, never on
    identity_checked_at: Phase 1 (echo match) re-stamps checked_at
    on every ok reverify probe, so a regularly probed gateway model
    was never stale and Phase 2 onboarding/weekly simply never ran
    for it (live audit 2026-12-23: 28 of 34 live Tier B verified
    models had identity_attempted_at null). A model with no
    conclusive Phase 2 yet is due (onboarding), then weekly.
    Suspects get a daily recheck, not every sweep: anomaly-first
    ordering let one suspect eat the whole budget forever and
    starve weekly checks (audit 2026-12-16). Same for attempts
    that returned "unknown" — stamp and back off a day.
    """
    candidates = []
    for model_entry in entry["models"]:
        phase2_at = model_entry.get("identity_phase2_at")
        stale = not isinstance(phase2_at, (int, float)) or \
            now - int(phase2_at) >= config.IDENTITY_RECHECK_SECS
        attempted = model_entry.get("identity_attempted_at")
        recent_attempt = isinstance(attempted, (int, float)) \
            and now - int(attempted) < 86400
        anomaly = (model_entry.get("identity") == "suspect"
                   and isinstance(phase2_at, (int, float))
                   and now - int(phase2_at) >= 86400)
        if (stale or anomaly) and not recent_attempt:
            candidates.append(model_entry)
    return candidates


def _execute_identity(adapter, entry: dict, model_entry: dict,
                      now: int) -> None:
    """Run one due Phase 2 check and fold its evidence in."""
    model_entry["identity_attempted_at"] = now
    status, notes, evidence = identity_phase2(
        adapter, model_entry["id"], model_entry.get("context_length", 0)
    )
    _fold_identity_evidence(entry, adapter, model_entry, evidence, now)
    log.info("%s: identity %s status=%s attempts=%d ok=%d outcomes=%s",
             entry.get("provider_id"), model_entry["id"], status,
             evidence["attempts"], evidence["ok"], evidence["outcomes"])
    if status in ("verified", "suspect"):
        model_entry["identity"] = status
        model_entry["identity_checked_at"] = now
        model_entry["identity_phase2_at"] = now
        model_entry["identity_notes"] = notes


def _refresh_stated_from_discovery(model_entry: dict, discovered: dict) -> None:
    """Fresh provider-stated context/vision win; stated tools only fill
    a gap (a probe-measured tools verdict outranks the catalog claim).
    Applied every sweep, not only on a due reverify probe: stated
    metadata is free to refresh and must not wait out the 24h reverify
    cadence — or a transient probe — to reach the catalog (Requesty
    context/vision stayed 0/None after the stated harvest landed
    because its models were not due that sweep, 2026-12-18)."""
    if discovered.get("context_length"):
        model_entry["context_length"] = discovered["context_length"]
    if model_entry.get("supports_tools") is None:
        model_entry["supports_tools"] = discovered.get("supports_tools")
    if discovered.get("supports_vision") is not None:
        model_entry["supports_vision"] = discovered["supports_vision"]
    # Fresh presence verdict wins, including False (delisted fixed id);
    # a sweep that could not fetch /models states None and must not
    # erase the last known verdict.
    if isinstance(discovered.get("upstream_listed"), bool):
        model_entry["upstream_listed"] = discovered["upstream_listed"]


def _run_live(adapter, entry: dict, pstate: dict, discovered: list[dict],
              now: int, deadline: float | None, identity_budget: dict) -> None:
    spec = adapter.spec
    pid = spec.provider_id
    entry["verification_status"] = "live_probed"
    pstate.setdefault("dead", {})
    pstate.setdefault("auth_holds", {})
    existing = {m["id"]: m for m in entry.get("models", [])}
    discovered_by_id = {m["id"]: m for m in discovered}
    for mid, model_entry in existing.items():
        if mid in discovered_by_id:
            _refresh_stated_from_discovery(model_entry, discovered_by_id[mid])
    auth_hold = False

    def over_deadline() -> bool:
        return deadline is not None and time.time() > deadline

    # 1) Re-verify published models that aged out (still listed upstream).
    # Upstream-listed models probe first: a delisted fixed id answering
    # auth must not auth-hold the provider before listed models get
    # their probe (SEA-LION 2026-12-19: key was fine, Llama delisted).
    for mid in sorted(existing, key=lambda m: (
            existing[m].get("upstream_listed") is False, m)):
        if auth_hold or over_deadline():
            break
        model_entry = existing[mid]
        if mid not in discovered_by_id:
            continue  # delisting handled below
        last = model_entry.get("last_verified")
        if isinstance(last, (int, float)) and last and now - int(last) < spec.reverify_interval_secs:
            continue
        probe = adapter.probe(mid)
        _stamp_provider_probe(entry, adapter, probe, now)
        outcome = _effective_outcome(adapter, probe)
        if outcome == "ok":
            pstate["strikes"].pop(mid, None)
            pstate["auth_holds"].pop(mid, None)
            _refresh_from_probe(model_entry, spec, probe, now)
        elif outcome == "auth":
            model_entry["last_probe_at"] = now
            model_entry["last_probe_outcome"] = "auth"
            if model_entry.get("upstream_listed") is False:
                # Delisted fixed id: per-model gate, not a credential
                # failure. Keep the entry (Z.ai flash ids are unlisted
                # but alive), stamp, and move on.
                log.info("%s: model %s auth on delisted id; not holding", pid, mid)
            elif _auth_block(pstate, mid, now):
                auth_hold = True
                log.warning("%s: auth failure during reverify; holding provider", pid)
            else:
                pstate["strikes"].pop(mid, None)
                existing.pop(mid)
                log.info("%s: model %s auth-blocked %d sweeps; per-model dead",
                         pid, mid, _AUTH_HOLD_LIMIT)
        elif outcome == "dead":
            pstate["strikes"].pop(mid, None)
            pstate["dead"][mid] = now
            existing.pop(mid)
            log.info("%s: model %s dead on reverify; removed", pid, mid)
        else:
            # Transient reverify failure: counts against success_rate
            # while the entry survives (auth/dead remove or hold, and
            # are credential/upstream events, not model unreliability).
            model_entry["last_probe_at"] = now
            model_entry["last_probe_outcome"] = "transient"
            if _account_gated(probe):
                log.info("%s: model %s account-gated; keeping, no strike",
                         pid, mid)
                continue
            model_entry["probe_total"] = int(model_entry.get("probe_total") or 0) + 1
            if _strike(pstate, mid, now) >= config.MAX_STRIKES:
                pstate["strikes"].pop(mid, None)
                existing.pop(mid)
                log.info("%s: model %s expired after repeated transient failures", pid, mid)

    # 2) Delisting strikes for published models missing from the
    #    discovery list. An empty list strikes too when the primary
    #    fetch answered 200 (authoritative empty: every free model
    #    delisted at once, Empero 2026-12-24); only a failed fetch
    #    (discovery_fetch_ok False) means 'unknown', never delisting.
    #    Live models still get MAX_STRIKES spaced episodes, so one
    #    glitchy empty response cannot clear a probed provider.
    if discovered or adapter.discovery_fetch_ok:
        for mid in sorted(list(existing)):
            if mid not in discovered_by_id:
                if _strike(pstate, mid, now) >= config.MAX_STRIKES:
                    pstate["strikes"].pop(mid, None)
                    existing.pop(mid)
                    log.info("%s: model %s delisted upstream; removed", pid, mid)

    # 3) New-model drain: snapshot baseline silently, cap probes per sweep.
    new_ids = sorted(set(discovered_by_id) - set(existing))
    if new_ids and not pstate["snapshot_taken"]:
        pstate["snapshot_taken"] = True
        log.info("%s: baseline snapshot, %d models pending", pid, len(new_ids))
    pending = set(pstate["pending"]) | set(new_ids)
    pending -= set(existing)
    pending = {mid for mid in pending if mid in discovered_by_id}
    # Dead-memory (see _DEAD_TTL_SECS): prune delisted/expired records,
    # then keep recently-dead models out of this sweep's drain.
    pstate["dead"] = {
        mid: at for mid, at in pstate["dead"].items()
        if mid in discovered_by_id and now - at < _DEAD_TTL_SECS
    }
    pstate["auth_holds"] = {
        mid: n for mid, n in pstate["auth_holds"].items()
        if mid in discovered_by_id
    }
    pending -= set(pstate["dead"])
    drained = 0
    drain_cap = spec.max_new_probes_per_run or config.MAX_NEW_PROBES_PER_PROVIDER
    for mid in sorted(pending):
        if auth_hold or over_deadline() or drained >= drain_cap:
            break
        if _strike_blocks(pstate, mid, now):
            pending.discard(mid)
            continue
        probe = adapter.probe(mid)
        _stamp_provider_probe(entry, adapter, probe, now,
                              has_published=bool(existing))
        drained += 1
        outcome = _effective_outcome(adapter, probe)
        if outcome == "ok":
            pstate["strikes"].pop(mid, None)
            pstate["dead"].pop(mid, None)
            pstate["auth_holds"].pop(mid, None)
            fresh = _model_entry(spec, discovered_by_id[mid], now)
            _refresh_from_probe(fresh, spec, probe, now)
            existing[mid] = fresh
            pending.discard(mid)
        elif outcome == "auth":
            if _auth_block(pstate, mid, now):
                auth_hold = True
                log.warning("%s: auth failure during drain; holding provider", pid)
            else:
                pending.discard(mid)
                log.info("%s: model %s auth-blocked %d sweeps; per-model dead",
                         pid, mid, _AUTH_HOLD_LIMIT)
        elif outcome == "dead":
            pstate["dead"][mid] = now
            pending.discard(mid)
        elif _account_gated(probe):
            log.info("%s: model %s account-gated; stays pending, no strike",
                     pid, mid)
        else:
            _strike(pstate, mid, now)
    pstate["pending"] = sorted(pending)
    if pstate["snapshot_taken"] and not pending:
        pstate["baseline_done"] = True

    entry["models"] = sorted(existing.values(), key=lambda m: m["id"])

    # live_probed means a model answered a real probe; zero ok
    # evidence ever (models or none) is a catalog listing until one
    # probe succeeds (see _downgrade_unproven_live).
    _downgrade_unproven_live(entry)

    # 4) Identity Phase 2 (Tier B/C gateways only): onboarding + weekly,
    #    early on a Phase-1 anomaly, hard-capped across all gateways.
    if spec.trust_tier in ("B", "C") and not auth_hold:
        # Auth-held provider: identity canaries would only burn the
        # shared budget on the same credential failure (Dahl burned
        # 9 calls on an invalid key, 2026-12-23).
        candidates = _identity_candidates(entry, now)
        pool = identity_budget.get("pool")
        if pool is not None:
            # Defer to the sweep-wide pool: executing inline let
            # registry order decide who got the shared budget, so
            # early gateways' daily suspect rechecks (Requesty 3,
            # Kilo 6) repeatedly ate all 3 slots while late-registry
            # gateways (NaraRouter, APMix) had never been attempted
            # at all (live audit 2026-12-24). run_adapters executes
            # the pool oldest-first across every gateway.
            pool.extend((adapter, entry, m) for m in candidates)
        else:
            # Fair rotation: never-checked first, then oldest
            # conclusive Phase 2, then oldest attempt; no suspect
            # priority.
            candidates.sort(key=lambda m: (
                m.get("identity_phase2_at") or 0,
                m.get("identity_attempted_at") or 0))
            for model_entry in candidates:
                if identity_budget["remaining"] <= 0 or over_deadline():
                    break
                identity_budget["remaining"] -= 1
                _execute_identity(adapter, entry, model_entry, now)


def _run_promo_watch(adapter, entry: dict, pstate: dict, discovered: list[dict],
                     now: int, deadline: float | None, identity_budget: dict) -> None:
    """B.AI rotating-promo watch: one small slice (4 models) per 24h.

    - HTTP 200 -> publish as a verified active free promo.
    - "not_free" (400 insufficient_user_quota) -> the promo is simply not
      live right now: silently skipped, zero strikes, no expiry.
    - Anything else (transient/auth/dead) -> skipped for today, retried
      when the rotation comes back around. Nothing here ever strikes.
    Published promos are re-probed daily; a promo that stops answering
    200 (or turns not_free) leaves the entry the next day.
    """
    spec = adapter.spec
    entry["verification_status"] = "live_probed"
    if discovered:
        by_id = {m["id"]: m for m in discovered}
        for model_entry in entry.get("models", []):
            if model_entry["id"] in by_id:
                _refresh_stated_from_discovery(
                    model_entry, by_id[model_entry["id"]])
    if now - int(pstate.get("last_promo_at") or 0) < 86400 and entry.get("models"):
        # Daily cadence; published promos were re-checked yesterday.
        log.info("%s: promo watch daily cadence, %d published kept",
                 spec.provider_id, len(entry["models"]))
        return
    pstate["last_promo_at"] = now
    existing = {m["id"]: m for m in entry.get("models", [])}
    # Outcome counts for one summary line: not_free probes are silent
    # per-model by design, so without this a dead key (auth) and a
    # merely-not-free slice were indistinguishable in the sweep log
    # (B.AI 73 discovered / 0 published, 2026-12-19).
    outcomes: dict[str, int] = {}

    def counted_probe(mid: str) -> dict:
        probe = adapter.probe(mid)
        _stamp_provider_probe(entry, adapter, probe, now,
                              has_published=bool(existing))
        outcomes[probe["outcome"]] = outcomes.get(probe["outcome"], 0) + 1
        return probe

    # Re-check yesterday's published promos first.
    for mid in sorted(existing):
        if deadline is not None and time.time() > deadline:
            break
        probe = counted_probe(mid)
        if probe["outcome"] == "ok":
            _refresh_from_probe(existing[mid], spec, probe, now)
        else:
            existing.pop(mid)
    ids = sorted({m["id"] for m in discovered} - set(existing))
    if not ids:
        entry["models"] = sorted(existing.values(), key=lambda m: m["id"])
        log.info("%s: promo watch outcomes %s, %d published",
                 spec.provider_id, outcomes, len(entry["models"]))
        return
    cursor = pstate.get("promo_cursor", 0) % len(ids)
    slice_size = getattr(adapter, "PROMO_SLICE", 4)
    chosen = [ids[(cursor + i) % len(ids)] for i in range(min(slice_size, len(ids)))]
    pstate["promo_cursor"] = (cursor + len(chosen)) % len(ids)
    for mid in chosen:
        if deadline is not None and time.time() > deadline:
            break
        probe = counted_probe(mid)
        if probe["outcome"] == "ok":
            discovered_by_id = {m["id"]: m for m in discovered}
            fresh = _model_entry(spec, discovered_by_id.get(
                mid, {"id": mid, "context_length": 0,
                      "supports_tools": None}), now)
            _refresh_from_probe(fresh, spec, probe, now)
            existing[mid] = fresh
    entry["models"] = sorted(existing.values(), key=lambda m: m["id"])
    log.info("%s: promo watch slice %d/%d outcomes %s, %d published",
             spec.provider_id, len(chosen), len(ids), outcomes,
             len(entry["models"]))


def _openrouter_entry(catalog: dict, now: int) -> dict | None:
    models = catalog.get("provider_models", [])
    if not models:
        return None
    out_models = []
    for m in models:
        out_models.append({
            "id": m["id"],
            "context_length": m.get("context_length", 0),
            "supports_tools": bool(m.get("supports_tools")),
            "supports_vision": m.get("supports_vision"),
            "role_hint": role_hint(m["id"], m.get("supports_vision")),
            "category": config.CATEGORY_LLM_API,
            "billing": normalize_billing(m.get("billing")),
            "tiers": normalize_tiers(m.get("tiers")),
            "limits": normalize_limits(m.get("limits")),
            "identity": "verified",  # Tier A, first-party route
            "identity_checked_at": m.get("last_verified"),
            "identity_attempted_at": None,
            "identity_phase2_at": None,  # Tier A: no Phase 2, ever
            "identity_notes": None,
            "added_at": m.get("added_at", now),
            "last_verified": m.get("last_verified"),
            "latency_ms": m.get("latency_ms"),
            "latency_measured_at": m.get("latency_measured_at"),
            "latency_samples": list(m.get("latency_samples") or []),
            "probe_ok": int(m.get("probe_ok") or 0),
            "probe_total": int(m.get("probe_total") or 0),
            "last_probe_at": m.get("last_probe_at"),
            "last_probe_outcome": m.get("last_probe_outcome"),
        })
    return {
        "provider_id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "trust_tier": "A",
        "access_section": "truly_free",
        "requires_key": True,
        "claim_url": "https://openrouter.ai",
        "category": config.CATEGORY_LLM_API,
        "wire_format": "openai_compat",
        "verification_status": "live_probed",
        "last_discovery_at": now,
        "models": sorted(out_models, key=lambda m: m["id"]),
    }


def _keyless_provider_entries(catalog: dict, now: int) -> list[dict]:
    """Unified directory view for keyless endpoints (Pollinations today)."""
    entries = []
    for endpoint in catalog.get("keyless_endpoints", []):
        name = endpoint.get("name", "")
        if name == "Pollinations Text":
            stated = endpoint.get("model_metadata") or {}
            health_by_id = endpoint.get("model_health") or {}

            def _model(mid):
                # Per-model probe evidence from model_health: counters
                # and latency accumulate there (verifier), and
                # last_verified is this model's last ok probe, not the
                # endpoint stamp a sibling's ok may have set.
                h = health_by_id.get(mid) or {}
                last_ok = h.get("last_ok_at") or (
                    h.get("last_probe_at")
                    if h.get("last_probe_outcome") == "ok" else None)
                return {
                    "id": mid,
                    "context_length": (stated.get(mid) or {}).get(
                        "context_length") or 0,
                    "supports_tools": (stated.get(mid) or {}).get("supports_tools"),
                    "supports_vision": (stated.get(mid) or {}).get("supports_vision"),
                    "role_hint": role_hint(mid, (stated.get(mid) or {}).get("supports_vision")),
                    "category": config.CATEGORY_LLM_API,
                    "billing": normalize_billing({"offer_type": "free_tier", "requires_card": False, "requires_deposit": False}),
                    "tiers": [],
                    "limits": normalize_limits(config.POLLINATIONS_ANON_LIMITS),
                    "identity": "unknown",
                    "identity_checked_at": None,
                    "identity_attempted_at": None,
                    "identity_phase2_at": None,
                    "identity_notes": None,
                    "added_at": endpoint.get("added_at", now),
                    "last_verified": last_ok,
                    "latency_ms": h.get("latency_ms"),
                    "latency_measured_at": h.get("latency_measured_at"),
                    "latency_samples": list(h.get("latency_samples") or []),
                    "probe_ok": int(h.get("probe_ok") or 0),
                    "probe_total": int(h.get("probe_total") or 0),
                    "last_probe_at": h.get("last_probe_at"),
                    "last_probe_outcome": h.get("last_probe_outcome"),
                }

            models = [_model(mid) for mid in (
                item if isinstance(item, str)
                else item.get("id") if isinstance(item, dict) else None
                for item in endpoint.get("models", [])
            ) if isinstance(mid, str)]
            # Provider stamp from the endpoint's probe evidence: the
            # tombstone state (models=[]) still probes every sweep,
            # and that dead/transient answer is provider health a
            # model-derived stamp cannot see.
            health = [h for h in (endpoint.get("model_health") or {}).values()
                      if isinstance(h, dict)
                      and isinstance(h.get("last_probe_at"), int)
                      and h.get("last_probe_outcome") in (
                          "ok", "transient", "auth", "dead")]
            stamp = {"last_probe_at": None, "last_probe_outcome": None,
                     "last_probe_ok_at": None}
            if health:
                latest = max(health, key=lambda h: (
                    h["last_probe_at"], h["last_probe_outcome"] == "ok"))
                stamp["last_probe_at"] = latest["last_probe_at"]
                stamp["last_probe_outcome"] = latest["last_probe_outcome"]
                ok_ats = [h["last_probe_at"] for h in health
                          if h["last_probe_outcome"] == "ok"]
                stamp["last_probe_ok_at"] = max(ok_ats) if ok_ats else None
            entries.append({
                "provider_id": "pollinations",
                "name": "Pollinations",
                "base_url": endpoint.get("base_url", "https://text.pollinations.ai/openai"),
                "trust_tier": tier_for("pollinations"),
                "access_section": "truly_free",
                "requires_key": False,
                "claim_url": "https://pollinations.ai",
                "category": config.CATEGORY_LLM_API,
                "wire_format": "openai_compat",
                # live_probed only with an ok probe behind it; a
                # tombstone that has only ever answered dead is a
                # catalog listing with a dead stamp, not a success.
                "verification_status": (
                    "live_probed"
                    if stamp["last_probe_ok_at"] is not None
                    or any(m.get("probe_ok") for m in models)
                    else "catalog_listed"),
                "last_discovery_at": now,
                **stamp,
                "models": models,
            })
    return entries


def _emit_keyless_endpoint(catalog: dict, spec, entry: dict, now: int) -> None:
    if not spec.keyless_name:
        return
    endpoints = catalog.setdefault("keyless_endpoints", [])
    if not entry.get("models"):
        # Provider emptied (delisted/stale): stop advertising dead models
        # in keyless_endpoints[] forever (2026-12-16 audit).
        for endpoint in endpoints:
            if endpoint.get("name") == spec.keyless_name and endpoint.get("models"):
                endpoint["models"] = []
                log.info("%s: keyless endpoint models cleared", spec.provider_id)
        return
    ids = [m["id"] for m in entry["models"]]
    # last_verified = when a model last actually worked (newest own
    # ok evidence), never sweep time: models reverify on a 24h
    # cadence, so stamping now claimed a fresh success on sweeps
    # that probed nothing (LLM7 +12.0h, 2026-12-24). Publish-time
    # repair in publishers clamps persisted stamps the same way.
    evidence = [t for t in [entry.get("last_probe_ok_at")] + [
        m.get("last_verified") for m in entry["models"]]
        if isinstance(t, int) and not isinstance(t, bool) and t > 0]
    last_verified = max(evidence) if evidence else None
    for endpoint in endpoints:
        if endpoint.get("name") == spec.keyless_name:
            endpoint["models"] = ids
            endpoint["source"] = "adapter"
            # Provider scope for publish-time enrichment: model ids
            # repeat across providers, evidence must not cross over.
            endpoint["provider_id"] = spec.provider_id
            endpoint["last_verified"] = last_verified
            return
    endpoints.append({
        "name": spec.keyless_name,
        "provider_id": spec.provider_id,
        "source": "adapter",  # models are live-probed by the adapter
        "base_url": spec.keyless_base_url,
        "check_url": spec.keyless_check_url,
        "models": ids,
        "notes": f"Keyless free models via {spec.name}; an optional API key raises limits.",
        "added_at": now,
        "last_verified": last_verified,
    })


def _refresh_stated_model_fields(entry: dict, spec) -> None:
    """Stated spec truth (limits/billing/tiers) refreshes every sweep on
    every model, including carried entries — a corrected limit must not
    wait for a re-probe to reach the catalog (Gemini/NaraRouter stale
    limits, 2026-12-18). Probe-measured values still fill spec nulls."""
    for m in entry.get("models", []):
        if not isinstance(m, dict):
            continue
        old = m.get("limits") or {}
        measured = ({k: v for k, v in old.items() if v is not None}
                    if old.get("limit_source") == "measured" else {})
        m["limits"] = merge_measured_limits(
            spec.model_limits.get(m.get("id"), spec.default_limits), measured)
        m["billing"] = normalize_billing(spec.default_billing)
        m["tiers"] = normalize_tiers(spec.default_tiers)

def _prune_non_chat_family(entry: dict, pid: str) -> None:
    """Drop published guard/music-family models immediately.

    Reclassification is not delisting: waiting out 3 delisting strikes
    would keep assigning Router a safety classifier for chat turns
    (Groq prompt-guard/safeguard, Cloudflare llama-guard, 2026-12-19).
    """
    models = entry.get("models")
    if not isinstance(models, list):
        return
    kept = [m for m in models
            if not (isinstance(m, dict) and non_chat_family(m.get("id") or ""))]
    if len(kept) != len(models):
        log.info("%s: pruned %d non-chat family models",
                 pid, len(models) - len(kept))
        entry["models"] = kept


def run_adapters(state: dict, catalog: dict, deadline: float | None = None) -> dict:
    """Run every Round A adapter; returns a per-provider summary dict."""
    now = int(time.time())
    previous = {
        p["provider_id"]: p
        for p in catalog.get("providers_catalog", [])
        if isinstance(p, dict) and isinstance(p.get("provider_id"), str)
    }
    providers: dict[str, dict] = {}
    summary: dict[str, dict] = {}
    identity_budget = {"remaining": config.MAX_IDENTITY_CHECKS_PER_RUN,
                       "pool": []}

    openrouter = _openrouter_entry(catalog, now)
    if openrouter:
        _stamp_delisted_since(openrouter, [], now)
        providers["openrouter"] = openrouter
    for entry in _keyless_provider_entries(catalog, now):
        _stamp_delisted_since(entry, [], now)
        providers[entry["provider_id"]] = entry

    for adapter in build_adapters():
        spec = adapter.spec
        pid = spec.provider_id
        if not adapter.configured():
            log.info("%s: skipped (not configured)", pid)
            if pid in previous:
                # Stated spec fields always reflect the current spec,
                # even when the entry itself is carried untouched
                # (OrcaRouter kept requires_key=false from its
                # catalog-only era after promotion to a keyed adapter).
                previous[pid].update({
                    "name": spec.name,
                    "base_url": spec.base_url,
                    "trust_tier": spec.trust_tier,
                    "access_section": spec.access_section,
                    "requires_key": spec.requires_key,
                    "claim_url": spec.claim_url,
                    "wire_format": spec.wire_format,
                })
                _prune_non_chat_family(previous[pid], pid)
                _refresh_stated_model_fields(previous[pid], spec)
                _stamp_delisted_since(previous[pid], [], now)
                _apply_freshness(previous[pid], False, now)
                _downgrade_unproven_live(previous[pid])
                providers[pid] = previous[pid]
            continue
        pstate = _pstate(state, pid)
        # Published base_url is the spec template as-is. A templated
        # segment (Cloudflare "{account}") is the CONSUMER's own
        # account id to substitute; filling in Radar's own account id
        # published it in the public catalog and gave every consumer a
        # URL their token cannot call (2026-12-21 audit). Probing uses
        # the adapter's extras, never this published string.
        base_url = spec.base_url
        entry = previous.get(pid) or _provider_skeleton(spec, base_url)
        entry.update({
            "name": spec.name,
            "base_url": base_url,
            "trust_tier": spec.trust_tier,
            "access_section": spec.access_section,
            "requires_key": spec.requires_key,
            "claim_url": spec.claim_url,
            "category": config.CATEGORY_LLM_API,
            "wire_format": spec.wire_format,
        })
        if not isinstance(entry.get("models"), list):
            entry["models"] = []
        try:
            discovered = adapter.discover()
        except Exception as exc:  # noqa: BLE001 - adapters must never break the sweep
            log.warning("%s: discovery crashed (non-fatal): %s", pid, exc)
            discovered = []
        # Central backstop for adapters with custom discover paths
        # (catalog-only offers, fixed sets, promo watch).
        discovered = [m for m in discovered
                      if not non_chat_family(m.get("id") or "")]
        _prune_non_chat_family(entry, pid)
        try:
            if spec.probe_mode == PROBE_CATALOG_ONLY:
                _run_catalog_only(adapter, entry, discovered, now)
            elif spec.probe_mode == PROBE_CANARY:
                _run_canary(adapter, entry, pstate, discovered, now)
            elif spec.probe_mode == PROBE_PROMO_WATCH:
                _run_promo_watch(adapter, entry, pstate, discovered, now, deadline, identity_budget)
            else:
                _run_live(adapter, entry, pstate, discovered, now, deadline, identity_budget)
        except Exception as exc:  # noqa: BLE001
            log.warning("%s: runner crashed (non-fatal): %s", pid, exc)
        _refresh_stated_model_fields(entry, spec)
        _stamp_delisted_since(entry, discovered, now)
        # Freshness keys on the primary fetch answering 200, never on
        # a non-empty discover() list: fixed sets are non-empty by
        # construction even when upstream is gone (Atria 410).
        _apply_freshness(entry, adapter.discovery_fetch_ok, now)
        # Promo-watch/canary runners stamp live_probed on entry; the
        # downgrade is central so no runner can publish the claim
        # without an ok probe behind it (B.AI not_free, 2026-12-24).
        _downgrade_unproven_live(entry)
        providers[pid] = entry
        if spec.keyless_name:
            _emit_keyless_endpoint(catalog, spec, entry, now)
        identity_counts = {"verified": 0, "suspect": 0, "unknown": 0}
        for m in entry.get("models", []):
            identity_counts[m.get("identity", "unknown")] = identity_counts.get(m.get("identity", "unknown"), 0) + 1
        summary[pid] = {
            "discovered": len(discovered),
            "published": len(entry.get("models", [])),
            "verification_status": entry.get("verification_status"),
            "identity": identity_counts,
        }
        log.info(
            "%s: %d discovered, %d published (%s)",
            pid, len(discovered), len(entry.get("models", [])), entry.get("verification_status"),
        )

    # Identity Phase 2, sweep-wide: the shared budget goes to the
    # oldest due checks across every gateway (never-checked first,
    # then oldest conclusive Phase 2, then oldest attempt), not to
    # whichever gateway the registry happens to process first.
    pool = identity_budget["pool"]
    pool.sort(key=lambda item: (
        item[2].get("identity_phase2_at") or 0,
        item[2].get("identity_attempted_at") or 0,
        item[1].get("provider_id") or "",
        item[2].get("id") or ""))
    for adapter, entry, model_entry in pool:
        if identity_budget["remaining"] <= 0:
            break
        if deadline is not None and time.time() > deadline:
            break
        # The model may have been pruned after candidate selection
        # (non-chat family backstop runs before _run_live, but a
        # later adapter stage must never resurrect a removed model).
        if not any(m is model_entry for m in entry.get("models", [])):
            continue
        identity_budget["remaining"] -= 1
        _execute_identity(adapter, entry, model_entry, now)
    if pool:
        log.info("identity pool: %d due, %d executed, %d deferred",
                 len(pool),
                 config.MAX_IDENTITY_CHECKS_PER_RUN
                 - identity_budget["remaining"],
                 len(pool) - (config.MAX_IDENTITY_CHECKS_PER_RUN
                              - identity_budget["remaining"]))
        # Summary identity counts were taken before the pool ran.
        for pid, entry in providers.items():
            if pid in summary:
                counts = {"verified": 0, "suspect": 0, "unknown": 0}
                for m in entry.get("models", []):
                    counts[m.get("identity", "unknown")] = \
                        counts.get(m.get("identity", "unknown"), 0) + 1
                summary[pid]["identity"] = counts

    tier_rank = {"A": 0, "B": 1, "C": 2}
    catalog["providers_catalog"] = sorted(
        providers.values(),
        key=lambda p: (tier_rank.get(p.get("trust_tier", "B"), 1), p["provider_id"]),
    )
    return summary
