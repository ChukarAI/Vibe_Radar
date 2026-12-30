"""Vibe Radar pipeline entrypoint: python -m src.main"""
import copy
import json
import logging
import time

from . import config
from .extractor import (
    entity_key,
    extract_deals,
    load_state,
    merge_measured_limits,
    mark_entities,
    normalize_billing,
    mark_posts_seen,
    openrouter_deals,
    prefilter,
    save_state,
)
from .adapters.base import non_chat_family
from .multi import run_adapters
from .publishers import (
    audit_router_feed,
    build_router_feed,
    credit_offer_deals,
    drop_credit_grant_duplicates,
    new_credit_offer_deals,
    load_affiliates,
    publish_baseline_summary,
    publish_bluesky,
    publish_discord,
    publish_telegram,
    publish_x,
    push_router_feed_to_worker,
    update_feed,
    write_catalog,
)
from .sources import collect_posts, fetch_openrouter_free_models
from .verifier import deals_to_catalog_entries, reverify_catalog, verify_new_deals

log = logging.getLogger("vibe_radar")


def _load_catalog() -> dict:
    try:
        with open(config.CATALOG_PATH, encoding="utf-8") as fh:
            catalog = json.load(fh)
    except (OSError, ValueError):
        catalog = {}
    if not isinstance(catalog, dict):
        catalog = {}
    models = catalog.get("provider_models")
    endpoints = catalog.get("keyless_endpoints")
    catalog["provider_models"] = [
        m for m in models if isinstance(m, dict) and isinstance(m.get("id"), str)
        # Reclassification, not delisting: guard/music families leave
        # the Router chat chain now, not after reverify strikes.
        and not non_chat_family(m["id"])
    ] if isinstance(models, list) else []
    catalog["keyless_endpoints"] = [
        e for e in endpoints if isinstance(e, dict) and isinstance(e.get("name"), str)
    ] if isinstance(endpoints, list) else []
    providers_catalog = catalog.get("providers_catalog")
    catalog["providers_catalog"] = [
        p for p in providers_catalog
        if isinstance(p, dict) and isinstance(p.get("provider_id"), str)
    ] if isinstance(providers_catalog, list) else []
    return catalog


def _refresh_metadata(catalog: dict, models: list[dict]) -> None:
    live = {m["id"]: m for m in models}
    for entry in catalog["provider_models"]:
        m = live.get(entry["id"])
        if m:
            entry["context_length"] = m["context_length"]
            # A probe-verified supports_tools boolean is authoritative; the
            # /models metadata may only fill it when it was never probed.
            if entry.get("supports_tools") is None:
                entry["supports_tools"] = m["supports_tools"]
            if m.get("supports_vision") is not None:
                entry["supports_vision"] = m["supports_vision"]
        # Stated docs billing refreshes every sweep too: persisted
        # entries carried requires_card/deposit null while the docs
        # state no-card/no-deposit (2026-12-22 audit).
        entry["billing"] = normalize_billing(
            config.OPENROUTER_FREE_BILLING)
        # Stated docs limits refresh every sweep; measured fills gaps.
        _old = entry.get("limits") or {}
        entry["limits"] = merge_measured_limits(
            config.OPENROUTER_FREE_LIMITS,
            {k: v for k, v in _old.items() if v is not None}
            if _old.get("limit_source") == "measured" else {})


def _snapshot_baseline(state: dict, models: list[dict]) -> None:
    """On the first successful :free fetch, remember the initial ID set.

    Models in this snapshot are the silent baseline; any :free model that
    appears later is a genuine new deal and is announced normally, even
    while the baseline is still draining.
    """
    if state["baseline_complete"] or state.get("baseline_snapshot_taken"):
        return
    if not models:
        return
    state["baseline_pending"] = sorted({m["id"] for m in models})
    state["baseline_snapshot_taken"] = True
    log.info("Baseline snapshot: %d models pending verification", len(state["baseline_pending"]))


def _split_baseline_deals(deals: list[dict], pending_ids: set) -> tuple[list[dict], list[dict]]:
    """Partition fresh OpenRouter deals into (silent baseline, normal new)."""
    baseline = [d for d in deals if d.get("openrouter_id") in pending_ids]
    new = [d for d in deals if d.get("openrouter_id") not in pending_ids]
    return baseline, new


def _apply_baseline_outcomes(
    state: dict,
    verified: list[dict],
    retryable: list[dict],
    hold_all: bool = False,
) -> None:
    """Drain baseline_pending per-model after a verification round.

    - verified and dead (absent from both lists) exit immediately;
    - transient/retryable exit once they reach MAX_STRIKES strikes;
    - auth failures (and the missing-key case, hold_all) stay pending
      without incrementing strikes, since they carry no per-model signal.
    Sets baseline_complete once the snapshot has fully drained.
    """
    pending = set(state.get("baseline_pending", []))
    if not pending:
        return
    auth_mode = hold_all or any(
        d.get("_probe_outcome") == "auth" for d in retryable
    )
    keep: set = set()
    for deal in retryable:
        mid = deal.get("openrouter_id")
        if mid not in pending:
            continue
        if auth_mode or deal.get("_probe_outcome") == "auth":
            keep.add(mid)
            continue
        strikes = state["strikes"]
        strikes[mid] = strikes.get(mid, 0) + 1
        if strikes[mid] >= config.MAX_STRIKES:
            strikes.pop(mid, None)
            log.info("Baseline model %s exits pending after %d strikes", mid, config.MAX_STRIKES)
        else:
            keep.add(mid)
    for deal in verified:
        state["strikes"].pop(deal.get("openrouter_id"), None)
    state["baseline_pending"] = sorted(pending & keep)
    if state.get("baseline_snapshot_taken") and not state["baseline_pending"]:
        state["baseline_complete"] = True
        log.info("Baseline complete")


def _prune_strike_state(state: dict, catalog: dict) -> None:
    """Drop strike counters for entries no longer tracked.

    Tracked is wider than provider_models: a baseline-pending model
    is not in provider_models until it verifies, and a keyless model
    strikes under keyless:<endpoint>:<model>, not the endpoint key.
    Pruning to provider_models + endpoint keys wiped both counters
    every sweep, so scaledown/toolcall:free (transient HTTP 400 on
    every probe) struck 1, was pruned, and struck 1 again forever —
    baseline_pending never drained and baseline_complete stayed
    False for weeks (live audit 2026-12-30), and the keyless
    per-model removal after MAX_STRIKES was unreachable.
    """
    valid = {
        m["id"] for m in catalog.get("provider_models", [])
        if isinstance(m, dict) and isinstance(m.get("id"), str)
    }
    valid.update(
        mid for mid in state.get("baseline_pending", [])
        if isinstance(mid, str))
    for endpoint in catalog.get("keyless_endpoints", []):
        if not isinstance(endpoint, dict):
            continue
        name = endpoint.get("name")
        if not isinstance(name, str):
            continue
        valid.add(f"keyless:{name}")
        for model in endpoint.get("models", []):
            mid = model if isinstance(model, str) else (
                model.get("id") if isinstance(model, dict) else None)
            if isinstance(mid, str):
                valid.add(f"keyless:{name}:{mid}")
    if isinstance(state.get("strikes"), dict):
        state["strikes"] = {
            k: v for k, v in state["strikes"].items() if k in valid}
    if isinstance(state.get("strike_at"), dict):
        state["strike_at"] = {
            k: v for k, v in state["strike_at"].items() if k in valid}


def _seed_keyless(catalog: dict, state: dict) -> None:
    # Config endpoints are curated: if one is missing from the catalog
    # (expired before the tombstone fix, 2026-12-19 Pollinations), it is
    # re-seeded empty — discovery refresh + chat probes in the same
    # sweep decide what publishes, so re-seeding advertises nothing
    # unverified and an upstream recovery is picked up automatically.
    seeded = set(state["keyless_seeded"])
    present = {e["name"] for e in catalog["keyless_endpoints"]}
    seeded.update(present)
    for endpoint in config.KEYLESS_ENDPOINTS:
        if endpoint["name"] not in present:
            catalog["keyless_endpoints"].append(
                {**endpoint, "models": [], "added_at": int(time.time())})
            seeded.add(endpoint["name"])
    state["keyless_seeded"] = sorted(seeded)


# Internal per-endpoint probe state. model_health carries the probe
# counters/latency window verifier accumulates and model_metadata the
# provider-stated tools/vision/context multi reads; both used to
# round-trip through the published catalog, so Pollinations published
# two undocumented internal maps (live audit 2026-12-30) and simply
# stripping them at publish would reset the counters every sweep.
# They live in state/seen.json (keyless_state) instead: hydrated onto
# the endpoint before probing, harvested back before the checkpoint
# save, and stripped from every published copy by publishers.
_KEYLESS_STATE_FIELDS = ("model_health", "model_metadata")


def _hydrate_keyless_state(catalog: dict, state: dict) -> None:
    stored = state.get("keyless_state")
    if not isinstance(stored, dict):
        return
    for endpoint in catalog.get("keyless_endpoints", []):
        saved = stored.get(endpoint.get("name"))
        if not isinstance(saved, dict):
            continue
        for field in _KEYLESS_STATE_FIELDS:
            # A legacy published catalog still carrying the maps is
            # the migration source and wins over state; the harvest
            # after probing then moves it into state for good.
            if field not in endpoint and isinstance(
                    saved.get(field), dict):
                endpoint[field] = copy.deepcopy(saved[field])


def _harvest_keyless_state(catalog: dict, state: dict,
                           expired: list[dict] | None = None) -> None:
    stored = state.get("keyless_state")
    if not isinstance(stored, dict):
        stored = {}
        state["keyless_state"] = stored
    # Expired keyless endpoints too: an endpoint dropped after strikes
    # is re-seeded next sweep, and its accumulated counters must
    # survive the tombstone gap, not reset on recovery.
    endpoints = list(catalog.get("keyless_endpoints", []))
    endpoints += [e for e in (expired or [])
                  if isinstance(e, dict) and e.get("base_url")
                  and not e.get("id")]
    for endpoint in endpoints:
        name = endpoint.get("name")
        if not isinstance(name, str):
            continue
        fields = {field: copy.deepcopy(endpoint[field])
                  for field in _KEYLESS_STATE_FIELDS
                  if isinstance(endpoint.get(field), dict)}
        if fields:
            saved = stored.get(name)
            stored[name] = {**(saved if isinstance(saved, dict)
                               else {}), **fields}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    started = time.time()
    state = load_state()
    catalog = _load_catalog()
    affiliates = load_affiliates()
    or_key = config.env("OPENROUTER_API_KEY")

    models = fetch_openrouter_free_models()
    _seed_keyless(catalog, state)
    _hydrate_keyless_state(catalog, state)
    _snapshot_baseline(state, models)

    baseline_deals = []
    pending_ids = set(state.get("baseline_pending", []))
    if pending_ids:
        # Cooldown is bypassed for the snapshot partition; models outside
        # the snapshot are normal new deals and are announced as usual.
        all_deals = openrouter_deals(models, catalog, {"entities": {}})
        baseline_deals, new_deals = _split_baseline_deals(all_deals, pending_ids)
        log.info("Baseline: %d pending candidates, %d new models", len(baseline_deals), len(new_deals))
    else:
        new_deals = openrouter_deals(models, catalog, state)

    posts = collect_posts(seen_ids=set(state.get("posts", {})))
    candidates = prefilter(posts, state)
    llm_deals, processed = extract_deals(candidates, state)
    new_deals.extend(llm_deals)

    # Keyword-rejected posts need no further work; consuming them lets the
    # round-robin window advance instead of reprocessing the same front page.
    candidate_ids = {post["id"] for post in candidates}
    mark_posts_seen([post for post in posts if post["id"] not in candidate_ids], state)

    # One deal per entity per run.
    unique, seen_keys = [], set()
    for deal in new_deals:
        key = entity_key(deal)
        if key not in seen_keys:
            seen_keys.add(key)
            unique.append(deal)
    new_deals = unique

    # Shared probe deadline so verification can never eat the whole job budget.
    probe_deadline = time.time() + config.PROBE_TIME_BUDGET_SECS

    verified, retryable = verify_new_deals(new_deals, or_key, probe_deadline)
    baseline_verified, baseline_retryable = verify_new_deals(baseline_deals, or_key, probe_deadline)

    # If an LLM-routable deal could not be verified, leave its source posts
    # unseen so the next run retries it. Other published entities are protected
    # from duplicates by their cooldown keys.
    if any(deal.get("source") == "llm" for deal in retryable):
        log.info("Keeping %d LLM batches eligible for verification retry", len(processed))
    else:
        mark_posts_seen(processed, state)

    _apply_baseline_outcomes(state, baseline_verified, baseline_retryable, hold_all=not or_key)

    models_before = len(catalog["provider_models"])
    catalog, expired = reverify_catalog(catalog, state, or_key, probe_deadline)

    existing_ids = {m["id"] for m in catalog["provider_models"]}
    for entry in deals_to_catalog_entries(baseline_verified + verified):
        if entry["id"] not in existing_ids:
            catalog["provider_models"].append(entry)
            existing_ids.add(entry["id"])
    _refresh_metadata(catalog, models)

    # Round A: multi-provider adapters -> providers_catalog[] (additive;
    # the OpenRouter-only arrays above are untouched by the runner).
    adapter_summary = run_adapters(state, catalog, probe_deadline)
    for pid, info in adapter_summary.items():
        log.info(
            "Adapter %s: %d published models (%s)",
            pid, info["published"], info["verification_status"],
        )
    # Internal keyless probe state back into state/seen.json before
    # the checkpoint, so publish can strip it from the catalog
    # without resetting the counters (2026-12-30).
    _harvest_keyless_state(catalog, state, expired)
    # Checkpoint: adapter state (pending/strikes/dead-memory), post dedup
    # and cooldowns must survive a late publisher crash or job timeout
    # instead of rolling back the whole sweep (2026-12-16 audit).
    save_state(state)

    # Drop strike counters for entries no longer tracked (baseline
    # pending and keyless per-model keys are tracked too — see
    # _prune_strike_state).
    _prune_strike_state(state, catalog)

    # Publishers are best-effort; state (entity cooldowns, baseline flag)
    # is saved in finally so a publisher crash cannot roll back the sweep.
    try:
        write_catalog(catalog, affiliates)
        # One-time-credit providers surface in feed + announcement
        # channels too (owner 2026-12-23), provider-level and deduped
        # via state so repeat sweeps never re-announce.
        credit_deals = credit_offer_deals(catalog)
        fresh_credit_deals = new_credit_offer_deals(catalog, state)
        # An extractor deal claiming a credits_only provider's
        # signup grant duplicates the synthesized credits deal
        # (live 2026-12-25: two APMix free_tier/50M cards beside
        # the one-time 5M-weighted apmix:credits): never feed or
        # announce it; update_feed expires persisted copies.
        kept = drop_credit_grant_duplicates(verified, credit_deals)
        if len(kept) != len(verified):
            log.info("Dropped %d extractor deal(s) duplicating a "
                     "catalog credit grant", len(verified) - len(kept))
            verified = kept
        update_feed(
            verified + credit_deals, expired, affiliates,
            active_routable_ids={
                m["id"] for m in catalog["provider_models"]},
            active_routable_models={
                m["id"]: m for m in catalog["provider_models"]})

        # Phase 2: push the protected router feed (never committed to git;
        # skipped silently until the Worker is deployed and configured).
        router_feed = build_router_feed(catalog, affiliates)
        feed_problems = audit_router_feed(router_feed, catalog)
        if feed_problems:
            raise ValueError(
                "router feed audit failed: " + "; ".join(feed_problems[:20]))
        push_router_feed_to_worker(router_feed)

        if (
            models_before == 0
            and catalog["provider_models"]
            and not state.get("baseline_announced")
        ):
            # First populated catalog ever: one summary, never per-model cards.
            state["baseline_announced"] = True
            publish_baseline_summary(len(catalog["provider_models"]), affiliates)

        announce = verified + fresh_credit_deals
        if announce:
            publish_telegram(announce, affiliates)
            publish_discord(announce, affiliates)
            publish_x(announce, affiliates)
            publish_bluesky(announce, affiliates)
            mark_entities(verified, state)
    finally:
        save_state(state)

    log.info(
        "Run complete in %.1fs: %d new deals, %d expired, %d held for retry, %d models in catalog",
        time.time() - started, len(verified), len(expired), len(retryable) + len(baseline_retryable),
        len(catalog["provider_models"]),
    )


if __name__ == "__main__":
    main()