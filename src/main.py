"""Vibe Radar pipeline entrypoint: python -m src.main"""
import json
import logging
import time

from . import config
from .extractor import (
    entity_key,
    extract_deals,
    load_state,
    mark_entities,
    mark_posts_seen,
    openrouter_deals,
    prefilter,
    save_state,
)
from .publishers import (
    load_affiliates,
    publish_telegram,
    publish_x,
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
    ] if isinstance(models, list) else []
    catalog["keyless_endpoints"] = [
        e for e in endpoints if isinstance(e, dict) and isinstance(e.get("name"), str)
    ] if isinstance(endpoints, list) else []
    return catalog


def _refresh_metadata(catalog: dict, models: list[dict]) -> None:
    live = {m["id"]: m for m in models}
    for entry in catalog["provider_models"]:
        m = live.get(entry["id"])
        if m:
            entry["context_length"] = m["context_length"]
            entry.setdefault("supports_tools", m["supports_tools"])


def _seed_keyless(catalog: dict, state: dict) -> None:
    # Seeded names are remembered even after expiry so a dead endpoint is not
    # silently resurrected on the next run. New config entries still get added.
    seeded = set(state["keyless_seeded"])
    seeded.update(e["name"] for e in catalog["keyless_endpoints"])
    for endpoint in config.KEYLESS_ENDPOINTS:
        if endpoint["name"] not in seeded:
            catalog["keyless_endpoints"].append({**endpoint, "added_at": int(time.time())})
            seeded.add(endpoint["name"])
    state["keyless_seeded"] = sorted(seeded)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    started = time.time()
    state = load_state()
    catalog = _load_catalog()
    affiliates = load_affiliates()
    or_key = config.env("OPENROUTER_API_KEY")
    first_run = not state["baseline_complete"]

    models = fetch_openrouter_free_models()
    _seed_keyless(catalog, state)

    baseline_deals = []
    if first_run and models:
        # Verify a silent baseline without announcing every pre-existing model.
        baseline_deals = openrouter_deals(models, catalog, {"entities": {}})
        new_deals = []
        log.info("First run: %d baseline candidates", len(baseline_deals))
    else:
        new_deals = openrouter_deals(models, catalog, state)

    posts = collect_posts()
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

    if first_run and models and or_key and not baseline_retryable:
        state["baseline_complete"] = True

    catalog, expired = reverify_catalog(catalog, state, or_key, probe_deadline)

    existing_ids = {m["id"] for m in catalog["provider_models"]}
    for entry in deals_to_catalog_entries(baseline_verified + verified):
        if entry["id"] not in existing_ids:
            catalog["provider_models"].append(entry)
            existing_ids.add(entry["id"])
    _refresh_metadata(catalog, models)

    # Drop strike counters for entries no longer tracked.
    valid_strike_keys = existing_ids | {
        f"keyless:{e['name']}" for e in catalog["keyless_endpoints"]
    }
    state["strikes"] = {k: v for k, v in state["strikes"].items() if k in valid_strike_keys}

    write_catalog(catalog, affiliates)
    update_feed(verified, expired, affiliates)

    if verified:
        publish_telegram(verified, affiliates)
        publish_x(verified, affiliates)
        mark_entities(verified, state)
    save_state(state)

    log.info(
        "Run complete in %.1fs: %d new deals, %d expired, %d held for retry, %d models in catalog",
        time.time() - started, len(verified), len(expired), len(retryable) + len(baseline_retryable),
        len(catalog["provider_models"]),
    )


if __name__ == "__main__":
    main()