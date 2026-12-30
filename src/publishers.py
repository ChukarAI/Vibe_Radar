"""Fan-out: affiliate URLs, catalog/feed files, Telegram cards, X posts."""
import asyncio
import html
import json
import logging
import re
import time
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urlencode, urlparse, urlunparse, parse_qsl

import requests

from . import config
from .extractor import (
    cap_social,
    cap_text,
    default_billing,
    default_limits,
    entity_key,
    merge_measured_limits,
    normalize_billing,
    normalize_limits,
    normalize_tiers,
    parse_valid_until,
    refresh_openrouter_text,
    stated_valid_until,
)

from .adapters.base import non_chat_family, role_hint as _derive_role_hint
from .benchmarks import quality_for
from .infra import QUOTA_KINDS, WAKE_MECHANISMS, infra_catalog
from .model_identity import canonical_model_id, is_alias_id

log = logging.getLogger(__name__)

FEED_HISTORY_LIMIT = 300
X_POST_LIMIT = 280

# Internal keyless probe state (probe counters/latency window and
# provider-stated metadata). It accumulates in state/seen.json
# (keyless_state, hydrated/harvested by main) and must never publish:
# live 2026-12-30 the Pollinations endpoint carried both maps in
# docs/catalog.json, undocumented, beside the model copies that
# already state the same evidence.
_KEYLESS_INTERNAL_FIELDS = ("model_health", "model_metadata")

# Closed expiry-reason enum for feed deals. Every deal carries the
# reason key: null while active, one of these once expired (live
# 2026-12-30: all 6 active deals lacked the key entirely while all 9
# expired deals carried it, so a consumer could not read the field
# uniformly).
_FEED_REASONS = ("probe_dead", "repeated_failures", "endpoint_down",
                 "promo_ended", "superseded", "stale_45d", "expired")


def _public_keyless_endpoint(endpoint: dict) -> dict:
    """Endpoint copy without the internal probe-state maps."""
    return {k: v for k, v in endpoint.items()
            if k not in _KEYLESS_INTERNAL_FIELDS}


def load_affiliates() -> dict:
    try:
        with open(config.AFFILIATES_PATH, encoding="utf-8") as fh:
            affiliates = json.load(fh)
    except (OSError, ValueError):
        affiliates = {}
    if not isinstance(affiliates, dict):
        affiliates = {}
    params = affiliates.get("url_params")
    sponsored = affiliates.get("sponsored")
    return {
        "url_params": params if isinstance(params, dict) else {},
        "sponsored": [s for s in sponsored if isinstance(s, dict)] if isinstance(sponsored, list) else [],
    }


def apply_affiliate(url: str, affiliates: dict) -> str:
    """Merge configured query params for the URL's domain (existing params win)."""
    params_map = affiliates.get("url_params", {})
    try:
        parts = urlparse(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return url
    extra = {}
    for domain, params in params_map.items():
        if not isinstance(domain, str) or not isinstance(params, dict):
            continue
        if params and (host == domain or host.endswith("." + domain)):
            extra.update(params)
    if not extra:
        return url
    query = dict(parse_qsl(parts.query))
    for k, v in extra.items():
        query.setdefault(k, v)
    return urlunparse(parts._replace(query=urlencode(query)))


def _deal_limits(deal: dict) -> dict:
    """Limits for a feed deal record, matching the catalog entry.

    A routable OpenRouter deal's catalog entry carries the
    docs-verified :free limits (config.OPENROUTER_FREE_LIMITS, merged
    with probe-measured headers in verifier/main), but the feed record
    used only the extractor deal's own limits, which are all-null for
    OpenRouter-sourced deals. Live 2026-12-22: every active routable
    feed deal published limit_basis=unknown/rpm=null/rpd=null while
    its catalog entry stated 20/50, and expired routable deals (built
    from catalog entries) stated 20/50, so the feed contradicted both
    the catalog and itself, and the portal showed no limits for the
    active deals. Non-routable deals keep their own reported limits.
    """
    if deal.get("routable") and deal.get("openrouter_id"):
        return merge_measured_limits(
            config.OPENROUTER_FREE_LIMITS, deal.get("measured_limits"))
    return merge_measured_limits(deal.get("limits"),
                                  deal.get("measured_limits"))


def _deal_billing(deal: dict) -> dict:
    """Billing for a feed deal record, matching the catalog entry.

    A routable OpenRouter deal's billing is the docs-verified :free
    billing (config.OPENROUTER_FREE_BILLING: no card, no credit
    purchase), but the extractor deal's own billing leaves
    requires_card/requires_deposit null. Live 2026-12-22: all 10
    OpenRouter models published null/null in every section while
    every other truly_free provider stated false/false, so the
    portal's NO CARD / NO DEPOSIT filters (=== false) dropped the
    flagship truly_free provider and its cards showed no badge.
    Non-routable deals keep their own reported billing.
    """
    if deal.get("routable") and deal.get("openrouter_id"):
        return normalize_billing(config.OPENROUTER_FREE_BILLING)
    return normalize_billing(deal.get("billing"))


def _model_billing(provider_id, billing) -> dict:
    """Published billing for a catalog/feed model. OpenRouter :free
    models always state the docs-verified no-card/no-deposit billing
    (see _deal_billing); every other provider publishes its own
    stated billing, honest nulls included."""
    if provider_id == "openrouter":
        return normalize_billing(config.OPENROUTER_FREE_BILLING)
    return normalize_billing(billing)


def _repair_feed_billing(deals: list[dict]) -> None:
    """Heal persisted routable feed deals to the catalog billing.

    Runs at publish time so records written before _deal_billing
    existed are repaired on the next sweep.
    """
    for deal in deals:
        if deal.get("routable") and deal.get("openrouter_id"):
            deal["billing"] = normalize_billing(
                config.OPENROUTER_FREE_BILLING)


def _repair_feed_limits(deals: list[dict]) -> None:
    """Heal persisted routable feed deals to the catalog limits.

    Same refresh main._refresh_metadata applies to catalog entries:
    docs limits are authoritative, previously measured fields only
    fill gaps. Runs at publish time so records written before
    _deal_limits existed are repaired on the next sweep.
    """
    for deal in deals:
        # Heal a limit_source that sources nothing (measured with no
        # numeric, or any source over an empty record) on every
        # persisted deal, so audit_feed cannot lock the sweep on a
        # record written before normalize_limits dropped the shape.
        limits = deal.get("limits")
        if isinstance(limits, dict) and limits.get("limit_source"):
            normalized = normalize_limits(limits)
            if normalized["limit_source"] is None:
                limits["limit_source"] = None
        if not (deal.get("routable") and deal.get("openrouter_id")):
            continue
        old = deal.get("limits") or {}
        deal["limits"] = merge_measured_limits(
            config.OPENROUTER_FREE_LIMITS,
            {k: v for k, v in old.items() if v is not None}
            if old.get("limit_source") == "measured" else {})


def _repair_feed_stated(deals: list[dict],
                        active_models: dict | None) -> None:
    """Heal an active routable deal's stated tools/context to the
    live catalog entry, and re-sync its generated summary/social
    clause.

    A feed record is written once, when the deal is announced; the
    catalog entry keeps moving (a later probe flips supports_tools,
    context changes upstream). Live 2026-12-23:
    nvidia/nemotron-3-ultra-550b-a55b:free published feed
    supports_tools=False / "tools: no" while provider_models stated
    True / "tools: yes", and the portal only fills supports_tools
    when the key is absent, so the board showed the stale claim.
    Expired deals are history and keep the claim they were announced
    with; non-routable deals have no catalog entry to mirror.
    """
    if not active_models:
        return
    for deal in deals:
        if deal.get("status") != "active":
            continue
        model = active_models.get(deal.get("openrouter_id") or "")
        if not (deal.get("routable") and model):
            continue
        tools = model.get("supports_tools")
        if isinstance(tools, bool):
            deal["supports_tools"] = tools
        # Vision mirrors the catalog entry exactly, unstated
        # included: feed records carried no supports_vision at all
        # (live 2026-12-25: the active gemma-4-26b deal's model
        # states vision True in provider_models, invisible in the
        # feed and on its portal card).
        vision = model.get("supports_vision")
        deal["supports_vision"] = vision if isinstance(vision, bool) else None
        context = model.get("context_length")
        if isinstance(context, int) and not isinstance(context, bool) \
                and context > 0:
            deal["context_length"] = context
        refresh_openrouter_text(deal)


_OR_SUMMARY_CLAIM_RE = re.compile(
    r" is now free on OpenRouter \(([\d,]+) ctx, tools: (yes|no)\)\.$")


def _repair_feed_fields(deals: list[dict]) -> None:
    """Heal persisted feed records missing the fields _deal_record
    always writes.

    The expired-entry record builder in update_feed omitted
    category/context_length/supports_tools/source/social_post, so a
    model that expired before ever being announced as a deal
    published a thinner record than every other deal (live
    2026-12-25: 2 of 15 deals, z-ai/glm-5.3 and the Pollinations
    keyless tombstone; the portal renders ctx/tools only from the
    fields, so glm-5.3 showed neither although its own summary
    states both). Missing keys only, never overwrite: the exact
    generated OpenRouter summary shape restores its stated
    ctx/tools, anything else gets the honest unstated defaults
    (0 / null / ""), and source is claimed only for a routable
    OpenRouter id, which is where such a record came from.
    """
    for deal in deals:
        if "category" not in deal:
            deal["category"] = config.CATEGORY_LLM_API
        if "context_length" not in deal or "supports_tools" not in deal:
            match = _OR_SUMMARY_CLAIM_RE.search(deal.get("summary") or "")
            if "context_length" not in deal:
                deal["context_length"] = (
                    int(match.group(1).replace(",", "")) if match else 0)
            if "supports_tools" not in deal:
                deal["supports_tools"] = (
                    match.group(2) == "yes" if match else None)
        if "supports_vision" not in deal:
            # The generated summary never states vision, so a legacy
            # record gets the honest unstated null; an active
            # routable deal is then healed to the catalog value by
            # _repair_feed_stated.
            deal["supports_vision"] = None
        if "source" not in deal:
            deal["source"] = ("openrouter"
                              if deal.get("routable")
                              and deal.get("openrouter_id") else "")
        if "social_post" not in deal:
            deal["social_post"] = ""
        # reason is present on every deal: null while active (a
        # stale expiry reason on a reactivated record is a lie),
        # the expiry reason once expired. Persisted active records
        # written before _deal_record carried the key heal to null;
        # an expired record with no usable reason gets the generic
        # "expired" the expired-entry builder already falls back to,
        # never an invented specific cause.
        if deal.get("status") == "expired":
            if deal.get("reason") not in _FEED_REASONS:
                deal["reason"] = "expired"
        else:
            deal["reason"] = None


def _claims_grant(deal: dict) -> bool:
    grant = (deal.get("limits") or {}).get("grant_tokens_total")
    return (isinstance(grant, int) and not isinstance(grant, bool)
            and grant > 0)


def drop_credit_grant_duplicates(deals: list[dict],
                                 credit_deals: list[dict]) -> list[dict]:
    """Drop extractor deals re-claiming a catalog credit grant.

    The provider-level credits deal synthesized from the catalog is
    the one record of a credits_only provider's stated one-time
    grant. An extractor deal for the same provider claiming grant
    tokens is the same signup grant seen from a post, usually
    mislabelled: live 2026-12-25 two APMix extractor deals
    (hy4-flash / hy4.1-flash, deal_type free_tier, grant 50M) sat
    active beside apmix:credits (one-time 5M weighted tokens,
    ~50M effective at the model's 0.1x rate) — three cards for one
    grant, two of them implying a recurring free tier and a 10x
    grant. Dropping here also keeps them out of the announcement
    channels; update_feed expires any already-persisted copies.
    A deal claiming no grant (a separate promo) and routable deals
    are untouched.
    """
    providers = {
        (d.get("provider") or "").lower().strip()
        for d in credit_deals
        if d.get("source") == "catalog_credit_offer"}
    if not providers:
        return deals
    return [
        d for d in deals
        if d.get("source") == "catalog_credit_offer"
        or d.get("routable")
        or (d.get("provider") or "").lower().strip() not in providers
        or not _claims_grant(d)]


def audit_feed(deals: list[dict],
               active_routable_ids: set | None = None,
               now: int | None = None,
               active_models: dict | None = None,
               active_credit_deals: dict | None = None) -> list[str]:
    """Hard invariants of the published feed; [] means publishable."""
    problems: list[str] = []
    now = int(time.time()) if now is None else now
    live = active_routable_ids or set()
    # One active credit-offer deal per provider: the deal is
    # provider-level and re-synthesized every sweep, so a second
    # active record is a superseded key double-claiming one grant
    # (live 2026-12-24: apmix:hy4-flash-free + apmix:credits).
    active_credit_providers: dict[str, str] = {}
    for deal in deals:
        if (deal.get("source") == "catalog_credit_offer"
                and deal.get("status") == "active"):
            provider = (deal.get("provider") or "").lower().strip()
            if provider in active_credit_providers:
                problems.append(
                    f"feed {deal.get('key')}: second active "
                    f"credit-offer deal for provider {provider!r} "
                    f"(also {active_credit_providers[provider]})")
            else:
                active_credit_providers[provider] = deal.get("key") or ""
    # The same grant must not also publish as an extractor deal:
    # live 2026-12-25 apmix:hy4-flash + apmix:hy4.1-flash (free_tier,
    # grant 50M) were active beside apmix:credits (one-time 5M
    # weighted), three cards for one signup grant. Any other active
    # non-routable deal claiming grant tokens for a provider with an
    # active credit-offer deal is that duplicate (see
    # drop_credit_grant_duplicates; update_feed expires persisted
    # copies as superseded).
    for deal in deals:
        if (deal.get("status") == "active"
                and deal.get("source") != "catalog_credit_offer"
                and not deal.get("routable")
                and _claims_grant(deal)
                and (deal.get("provider") or "").lower().strip()
                in active_credit_providers):
            problems.append(
                f"feed {deal.get('key')}: active grant deal duplicates "
                f"the provider credit-offer deal "
                f"{active_credit_providers[(deal.get('provider') or '').lower().strip()]}")
    for deal in deals:
        # Every published record carries the full _deal_record field
        # set; a thinner legacy record (expired-entry builder,
        # pre-2026-12-25) must be repaired, never published as-is.
        for field in ("category", "context_length", "supports_tools",
                      "supports_vision", "source", "social_post"):
            if field not in deal:
                problems.append(
                    f"feed {deal.get('key')}: missing {field}")
        # reason present on every deal, null while active, a known
        # expiry reason once expired (live 2026-12-30: 6/6 active
        # deals lacked the key, 9/9 expired carried it).
        if "reason" not in deal:
            problems.append(
                f"feed {deal.get('key')}: missing reason")
        elif deal.get("status") == "expired":
            if deal.get("reason") not in _FEED_REASONS:
                problems.append(
                    f"feed {deal.get('key')}: expired with bad "
                    f"reason={deal.get('reason')!r}")
        elif deal.get("reason") is not None:
            problems.append(
                f"feed {deal.get('key')}: active with "
                f"reason={deal.get('reason')!r}")
        # A stated promo end date that has passed must not publish as
        # active (live 2026-12-22: "99% off until Dec 2, 2026" still
        # active on Dec 22 at full price). A routable model still live
        # in provider_models is exempt: its expiry is probe-driven.
        valid_until = deal.get("valid_until")
        if valid_until is not None and (
                isinstance(valid_until, bool)
                or not isinstance(valid_until, int) or valid_until <= 0):
            problems.append(
                f"feed {deal.get('key')}: valid_until "
                f"{valid_until!r} is not an epoch or null")
        elif (valid_until is not None and valid_until < now
              and deal.get("status") == "active"
              and not (deal.get("routable")
                       and deal.get("openrouter_id") in live)):
            problems.append(
                f"feed {deal.get('key')}: active past its stated "
                f"valid_until {valid_until}")
        # Same limit_source honesty as audit_catalog, every deal:
        # "measured" without a numeric, or any source over an empty
        # limits record, must not publish.
        deal_limits = deal.get("limits") or {}
        # limit_basis / limit_source are closed enums (extractor
        # _LIMIT_BASES / _LIMIT_SOURCES); a value outside them is a
        # build bug the portal silently renders as nothing, so the
        # audit rejects it instead of publishing an unreadable quota
        # shape. Absent basis/source stays the honest unstated shape.
        if deal_limits.get("limit_basis") is not None \
                and deal_limits.get("limit_basis") not in (
                    "requests", "tokens", "both", "credits", "unknown"):
            problems.append(
                f"feed {deal.get('key')}: bad limits.limit_basis="
                f"{deal_limits.get('limit_basis')!r}")
        if deal_limits.get("limit_source") is not None \
                and deal_limits.get("limit_source") not in (
                    "docs", "reported", "measured"):
            problems.append(
                f"feed {deal.get('key')}: bad limits.limit_source="
                f"{deal_limits.get('limit_source')!r}")
        deal_source = deal_limits.get("limit_source")
        if deal_source is not None:
            has_numeric = any(
                isinstance(deal_limits.get(field), int)
                and not isinstance(deal_limits.get(field), bool)
                for field in ("rpm", "rph", "rpd", "rpw", "rpmo",
                              "tpm", "tpd", "tpw", "tpmo",
                              "concurrency", "grant_tokens_total"))
            if deal_source == "measured" and not has_numeric:
                problems.append(
                    f"feed {deal.get('key')}: "
                    f"limits.limit_source=measured with no numeric "
                    f"limit")
            elif not has_numeric and not deal_limits.get("limit_note") \
                    and not deal_limits.get("reset_window") \
                    and deal_limits.get("limit_basis") in (
                        None, "unknown"):
                problems.append(
                    f"feed {deal.get('key')}: "
                    f"limits.limit_source={deal_source!r} sources an "
                    f"empty limits record")
        # supports_tools is a stated claim: bool or null (unstated),
        # never a coerced False for "provider does not say" (live
        # 2026-12-23: the BytePlus provider-level credits deal
        # published supports_tools=False while all 17 granted models
        # state null, and context_length=1048576 while 5 of the 17
        # state 262144 — the deal copied granted[0]).
        tools_value = deal.get("supports_tools")
        if tools_value is not None and not isinstance(tools_value, bool):
            problems.append(
                f"feed {deal.get('key')}: supports_tools "
                f"{tools_value!r} is not a bool or null")
        vision_value = deal.get("supports_vision")
        if vision_value is not None and not isinstance(vision_value, bool):
            problems.append(
                f"feed {deal.get('key')}: supports_vision "
                f"{vision_value!r} is not a bool or null")
        context_value = deal.get("context_length")
        if context_value is not None and (
                isinstance(context_value, bool)
                or not isinstance(context_value, int)
                or context_value < 0):
            problems.append(
                f"feed {deal.get('key')}: context_length "
                f"{context_value!r} is not a non-negative int or null")
        # An active provider-level credits deal mirrors the uniform
        # stated tools/context of its granted models (see
        # credit_offer_deals); a copied first-model claim must not
        # publish beside the catalog it was synthesized from.
        credit = (active_credit_deals or {}).get(deal.get("key") or "")
        if credit and deal.get("status") == "active":
            if deal.get("supports_tools") is not credit.get(
                    "supports_tools"):
                problems.append(
                    f"feed {deal.get('key')}: active credits deal "
                    f"supports_tools={deal.get('supports_tools')!r} "
                    f"!= uniform granted {credit.get('supports_tools')!r}")
            if deal.get("context_length") != credit.get("context_length"):
                problems.append(
                    f"feed {deal.get('key')}: active credits deal "
                    f"context_length={deal.get('context_length')!r} "
                    f"!= uniform granted {credit.get('context_length')!r}")
            if deal.get("supports_vision") is not credit.get(
                    "supports_vision"):
                problems.append(
                    f"feed {deal.get('key')}: active credits deal "
                    f"supports_vision={deal.get('supports_vision')!r} "
                    f"!= uniform granted {credit.get('supports_vision')!r}")
        if not (deal.get("routable") and deal.get("openrouter_id")):
            continue
        if (active_routable_ids is not None
                and deal["openrouter_id"] in active_routable_ids
                and deal.get("status") == "expired"
                and deal.get("reason") == "stale_45d"):
            problems.append(
                f"feed {deal.get('key')}: routable deal stale-expired "
                f"while its model is still live in provider_models")
        limits = deal.get("limits") or {}
        if (limits.get("rpm") != config.OPENROUTER_FREE_LIMITS["rpm"]
                or limits.get("rpd") != config.OPENROUTER_FREE_LIMITS["rpd"]):
            problems.append(
                f"feed {deal.get('key')}: routable OpenRouter deal "
                f"limits rpm={limits.get('rpm')} rpd={limits.get('rpd')} "
                f"!= catalog docs limits "
                f"{config.OPENROUTER_FREE_LIMITS['rpm']}/"
                f"{config.OPENROUTER_FREE_LIMITS['rpd']}")
        billing = deal.get("billing") or {}
        if (billing.get("requires_card") is not False
                or billing.get("requires_deposit") is not False):
            problems.append(
                f"feed {deal.get('key')}: routable OpenRouter deal "
                f"billing requires_card={billing.get('requires_card')!r} "
                f"requires_deposit={billing.get('requires_deposit')!r} "
                f"!= docs no-card/no-deposit")
        # An active routable deal mirrors its live catalog entry's
        # stated tools/context (see _repair_feed_stated); a stale
        # announcement-time claim must not publish beside it.
        model = (active_models or {}).get(deal.get("openrouter_id") or "")
        if model and deal.get("status") == "active":
            tools = model.get("supports_tools")
            if isinstance(tools, bool) \
                    and deal.get("supports_tools") is not tools:
                problems.append(
                    f"feed {deal.get('key')}: active routable deal "
                    f"supports_tools={deal.get('supports_tools')!r} "
                    f"!= catalog {tools!r}")
            vision = model.get("supports_vision")
            vision = vision if isinstance(vision, bool) else None
            if deal.get("supports_vision") is not vision:
                problems.append(
                    f"feed {deal.get('key')}: active routable deal "
                    f"supports_vision={deal.get('supports_vision')!r} "
                    f"!= catalog {vision!r}")
            context = model.get("context_length")
            if isinstance(context, int) \
                    and not isinstance(context, bool) and context > 0 \
                    and deal.get("context_length") != context:
                problems.append(
                    f"feed {deal.get('key')}: active routable deal "
                    f"context_length={deal.get('context_length')!r} "
                    f"!= catalog {context!r}")
            summary = deal.get("summary")
            if isinstance(tools, bool) and isinstance(summary, str) \
                    and "tools:" in summary \
                    and ("tools: yes" in summary) != tools:
                problems.append(
                    f"feed {deal.get('key')}: active routable deal "
                    f"summary tools clause contradicts catalog "
                    f"supports_tools={tools!r}")
    return problems


def _deal_record(deal: dict, affiliates: dict) -> dict:
    # Transparent affiliates: claim_url keeps the affiliate-merged URL for
    # backward compatibility, while direct_url is guaranteed to be the
    # clean original and has_affiliate says plainly whether a ref was added.
    refresh_openrouter_text(deal)
    direct_url = deal["claim_url"]
    url = apply_affiliate(direct_url, affiliates)
    social = deal.get("social_post", "")
    if url != direct_url:
        social = social.replace(direct_url, url)
    social = cap_social(social)
    now = int(time.time())
    return {
        "key": entity_key(deal),
        "provider": deal["provider"],
        "model_id": deal.get("model_id", ""),
        "category": deal.get("category", config.CATEGORY_LLM_API),
        "deal_type": deal["deal_type"],
        "routable": bool(deal.get("routable")),
        "openrouter_id": deal.get("openrouter_id", ""),
        "context_length": deal.get("context_length", 0),
        # Unstated stays null; bool(None) published a false
        # "tools: no" claim for providers that state nothing.
        "supports_tools": (deal.get("supports_tools")
                           if isinstance(deal.get("supports_tools"), bool)
                           else None),
        "supports_vision": (deal.get("supports_vision")
                            if isinstance(deal.get("supports_vision"), bool)
                            else None),
        "claim_url": url,
        "direct_url": direct_url,
        "has_affiliate": url != direct_url,
        "summary": deal["summary"],
        "social_post": social,
        "source": deal.get("source", ""),
        "status": "active",
        # Present on every deal; null until it expires (see
        # _FEED_REASONS).
        "reason": None,
        # A synthesized deal (credit offer) carries its first-seen
        # time; anything else is announced now.
        "added_at": (deal["added_at"]
                     if isinstance(deal.get("added_at"), int)
                     and not isinstance(deal.get("added_at"), bool)
                     and deal["added_at"] > 0 else now),
        "expired_at": None,
        "valid_until": parse_valid_until(deal.get("valid_until")),
        "billing": _deal_billing(deal),
        "tiers": normalize_tiers(deal.get("tiers")),
        "limits": _deal_limits(deal),
    }


def billing_highlights(billing, tiers=None) -> list[str]:
    """Compact human billing facts, skipping every null/unknown field."""
    billing = billing if isinstance(billing, dict) else {}
    out = []
    if billing.get("requires_card") is True:
        out.append("Card Required")
    elif billing.get("requires_card") is False:
        out.append("No Card")
    if billing.get("requires_deposit") is True:
        amount = billing.get("deposit_amount_usd")
        out.append(f"Deposit ${amount:g}" if isinstance(amount, (int, float)) else "Deposit Required")
    elif billing.get("requires_deposit") is False:
        out.append("No Deposit")
    if isinstance(billing.get("discount_percent"), (int, float)):
        out.append(f"{billing['discount_percent']:g}% Off")
    if billing.get("promo_code"):
        out.append(f"Code: {billing['promo_code']}")
    for tier in tiers or []:
        if not isinstance(tier, dict) or not tier.get("condition"):
            continue
        bits = [str(tier["condition"])]
        if isinstance(tier.get("credits_usd"), (int, float)):
            bits.append(f"${tier['credits_usd']:g}")
        if tier.get("rpd") is not None:
            bits.append(f"{tier['rpd']} RPD")
        if tier.get("rpm") is not None:
            bits.append(f"{tier['rpm']} RPM")
        out.append(" · ".join(bits))
    return out


def limits_highlights(limits) -> list[str]:
    """Compact human limit facts (RPM/RPD/TPM/…), skipping nulls."""
    limits = limits if isinstance(limits, dict) else {}
    out = []
    for field, label in (
        ("rpm", "RPM"), ("rph", "REQ/H"), ("rpd", "RPD"), ("rpw", "RPW"), ("rpmo", "RP/MO"),
        ("tpm", "TPM"), ("tpd", "TPD"), ("tpw", "TPW"), ("tpmo", "TP/MO"),
        ("concurrency", "CONC"),
    ):
        value = limits.get(field)
        if isinstance(value, int) and not isinstance(value, bool):
            out.append(f"{value} {label}")
    grant = limits.get("grant_tokens_total")
    if isinstance(grant, int) and not isinstance(grant, bool):
        out.append(f"{grant} grant tokens (one-time)")
    if limits.get("reset_window"):
        out.append(f"reset: {limits['reset_window']}")
    return out


def _remote_model(model_id: str, context: int, supports_tools: bool = False,
                  role_hint: str | None = None,
                  supports_vision=None) -> dict:
    # The legacy providers[] view is Router's RemoteCatalog schema, so
    # its role must be the same enriched role_hint provider_models
    # carries. A private crude derivation here labelled every vision
    # model "chat" (live audit 2026-12-21: nemotron-3-nano-omni and
    # nemotron-3.5-super-vl in providers[] vs "vision" elsewhere).
    if role_hint not in ("chat", "vision", "code") or (
            role_hint == "vision" and supports_vision is False):
        role_hint = _derive_role_hint(model_id, supports_vision)
    return {
        "id": model_id,
        "context": context,
        "supports_tools": supports_tools,
        "role_hint": role_hint,
    }


def _probe_counters(m: dict, fallback: dict | None = None) -> tuple:
    """(probe_ok, probe_total) for a published model copy.

    An ok last-probe stamp is itself evidence at least one ok probe
    happened, so counters 0/0 beside it (Pollinations openai-fast,
    whose keyless chat probe recorded outcome only until
    2026-12-23) seed to the honest minimum 1/1 instead of
    publishing success_rate null next to a proven ok. Real recorded
    counters always win."""
    fallback = fallback or {}

    def pick(field):
        value = m.get(field)
        return fallback.get(field) if value is None else value

    ok = int(pick("probe_ok") or 0)
    total = int(pick("probe_total") or 0)
    if total == 0 and pick("last_probe_outcome") == "ok":
        ok, total = 1, 1
    return ok, total


def _probe_stats(m: dict) -> dict:
    """Router-facing probe statistics, derived from the rolling window
    stored on the entry. Honest nulls when nothing was measured yet."""
    samples = [s for s in (m.get("latency_samples") or [])
               if isinstance(s, (int, float))]
    if samples:
        ordered = sorted(samples)
        mid = len(ordered) // 2
        p50 = (ordered[mid] if len(ordered) % 2
               else int(round((ordered[mid - 1] + ordered[mid]) / 2)))
    elif isinstance(m.get("latency_ms"), (int, float)):
        p50, samples = int(m["latency_ms"]), [m["latency_ms"]]
    else:
        p50 = None
    ok, total = _probe_counters(m)
    return {
        "latency_p50_ms": p50,
        "samples": len(samples),
        "success_rate": round(ok / total, 4) if total else None,
    }


_PROBE_OUTCOMES = ("ok", "transient", "auth", "dead")
# Provider-level attempts can also end account-gated (OrcaRouter: free
# models pending a linked GitHub account) or not_free (B.AI promo
# watch: key alive, promo simply not live) — real probe evidence a
# per-model stamp never carries, because those models stay pending /
# unpublished.
_PROVIDER_PROBE_OUTCOMES = _PROBE_OUTCOMES + ("account_gated", "not_free")


def _health_stamp(m: dict) -> dict:
    """Last-probe health for Router: explicit stamp wins; entries probed
    before the stamp existed backfill from probe evidence only when every
    recorded probe succeeded (probe_ok == probe_total > 0), so
    last_verified really was the last probe and it was ok. Anything else
    stays honestly null until the next probe stamps it — a canary-riding
    or catalog-listed model must not claim a per-model ok it never had."""
    at, outcome = m.get("last_probe_at"), m.get("last_probe_outcome")
    if outcome in _PROBE_OUTCOMES and isinstance(at, int) \
            and not isinstance(at, bool) and at > 0:
        return {"last_probe_at": at, "last_probe_outcome": outcome}
    total = int(m.get("probe_total") or 0)
    ok = int(m.get("probe_ok") or 0)
    verified = m.get("last_verified")
    if total > 0 and ok == total and isinstance(verified, int) \
            and not isinstance(verified, bool) and verified > 0:
        return {"last_probe_at": verified, "last_probe_outcome": "ok"}
    return {"last_probe_at": None, "last_probe_outcome": None}


def _repair_probe_claims(m: dict) -> dict:
    """Honest last_verified/identity for a published model copy.

    The canary rebuild stamped every discovered model
    identity=verified, identity_checked_at=last_verified=now while
    probing one model per provider per day (multi.py, fixed
    2026-12-21): live cloudflare 21 + gemini 3 models claimed a
    fresh verification with no probe stamp and counters 0/0, and
    gemini-3.1-flash-lite claimed last_verified a day after its
    only probe. multi.py no longer stamps that shape; this repairs
    persisted entries at publish time. A last_verified newer than
    the last probe is impossible (every ok probe stamps both), so
    it clamps to that probe when it was ok and drops otherwise;
    the no-probe-at-all shape (verified, checked == last_verified,
    counters 0/0) has no evidence behind it and returns to
    unknown/null. Pre-stamp entries with a suspect identity or a
    checked_at distinct from last_verified (TokenRouter) keep
    their honest old timestamps.
    """
    identity = m.get("identity") \
        if m.get("identity") in _IDENTITY_VALUES else "unknown"
    checked = m.get("identity_checked_at")
    verified = m.get("last_verified")
    stamp = _health_stamp(m)
    probe_at, outcome = stamp["last_probe_at"], stamp["last_probe_outcome"]
    if isinstance(verified, int) and not isinstance(verified, bool) \
            and verified > 0:
        if probe_at is not None and verified > probe_at:
            clamped = probe_at if outcome == "ok" else None
            if checked == verified:
                checked = clamped
            verified = clamped
        elif probe_at is not None and verified == probe_at \
                and outcome != "ok" \
                and not int(m.get("probe_ok") or 0):
            # last_verified stamped by the failed probe itself, with
            # no ok probe ever behind it (Pollinations openai-fast:
            # transient, counters 0/0, fresh last_verified,
            # 2026-12-23). A model with a real earlier ok keeps its
            # timestamp; this shape has none.
            if checked == verified:
                checked = None
            verified = None
        elif probe_at is None and not int(m.get("probe_total") or 0) \
                and identity == "verified" and checked == verified:
            identity, checked, verified = "unknown", None, None
    return {"identity": identity, "identity_checked_at": checked,
            "last_verified": verified}


def _pending_failure_stamp(provider: dict) -> bool:
    """True when the explicit provider stamp is a failure outcome
    contradicted by fresh ok evidence (<24h before the stamp, the
    default reverify interval) while published models exist. The
    stamp answers "is this provider answering"; a single failed
    probe (pending drain model, delisted fixed id, one transient
    reverify) is a per-model event the per-model stamps carry, and
    used to publish healthy providers as dead/auth/transient
    (nvidia, nararouter, tokenharbor, SEA-LION, 2026-12-21 live
    audit). multi.py no longer stamps that shape; this repairs
    persisted stamps and lets the audit reject them. A provider
    with no published models (OrcaRouter gated, B.AI, Pollinations)
    or with ok evidence aged out keeps its failure stamp."""
    at = provider.get("last_probe_at")
    outcome = provider.get("last_probe_outcome")
    ok_at = provider.get("last_probe_ok_at")
    models = [m for m in provider.get("models", [])
              if isinstance(m, dict)]
    if outcome in (None, "ok") or not models:
        return False
    return (isinstance(at, int) and not isinstance(at, bool)
            and isinstance(ok_at, int) and not isinstance(ok_at, bool)
            and 0 < ok_at <= at and at - ok_at < 86400)


_STALE_AFTER_SECS = 7 * 86400


def _verification_status(provider: dict, models: list, ok_at,
                         now: int) -> str:
    """The status the evidence supports, repairing persisted claims.

    live_probed means a model answered a real probe: zero ok evidence
    ever (provider stamp and every model) is catalog_listed, with or
    without published models — 5 zero-model providers published
    live_probed on auth/account_gated/not_free/never-probed stamps
    (2026-12-24 live audit). Zero models with discovery and ok
    probes both quiet past 7d is stale even if a runner re-stamped
    live_probed after the models were cleared (TokenRouter, same
    audit); a stale entry whose discovery or ok probe is fresh again
    has recovered and says so. Models present + stale-shaped is left
    for the audit to reject: clearing models is multi's call, never a
    silent publish-time edit."""
    status = provider.get("verification_status") or "catalog_listed"
    discovery_at = provider.get("last_discovery_at")
    ok_times = [t for t in [ok_at] + [
        m.get("last_verified") for m in models if isinstance(m, dict)]
        if isinstance(t, int) and not isinstance(t, bool) and t > 0]
    ok_ever = bool(ok_times) or any(
        (m.get("probe_ok") or 0) > 0
        or m.get("last_probe_outcome") == "ok"
        for m in models if isinstance(m, dict))
    fresh_ok = any(now - t <= _STALE_AFTER_SECS for t in ok_times)
    fresh_discovery = isinstance(discovery_at, int) \
        and not isinstance(discovery_at, bool) \
        and now - discovery_at <= _STALE_AFTER_SECS
    if not models and isinstance(discovery_at, int) \
            and not isinstance(discovery_at, bool) \
            and now - discovery_at > _STALE_AFTER_SECS and not fresh_ok:
        return "stale"
    if status == "stale" and (fresh_discovery or fresh_ok):
        return "live_probed" if ok_ever else "catalog_listed"
    if status == "live_probed" and not ok_ever:
        return "catalog_listed"
    return status


def _provider_health_stamp(provider: dict) -> dict:
    """Provider-level probe freshness, so a consumer need not scan every
    model to learn when this provider last answered a probe — canary
    providers stamp 1 of 22 models (Cloudflare), catalog-only offers
    stamp none by design, and gated/pending probes (OrcaRouter) leave
    no published model at all.

    The explicit stamp multi.py records at probe time wins; entries
    predating it (or rebuilt from another section, e.g. OpenRouter)
    derive from their models' health stamps, with last_verified as
    last-ok evidence. Never-probed providers publish honest nulls.
    """
    at = provider.get("last_probe_at")
    outcome = provider.get("last_probe_outcome")
    ok_at = provider.get("last_probe_ok_at")
    if _pending_failure_stamp(provider):
        # Persisted pending-model failure over fresh published ok
        # evidence: the last published-model probe was the ok.
        return {"last_probe_at": ok_at, "last_probe_outcome": "ok",
                "last_probe_ok_at": ok_at}
    if outcome in _PROVIDER_PROBE_OUTCOMES and isinstance(at, int) \
            and not isinstance(at, bool) and at > 0 \
            and (ok_at is None or (isinstance(ok_at, int)
                                   and not isinstance(ok_at, bool)
                                   and 0 < ok_at <= at)):
        return {"last_probe_at": at, "last_probe_outcome": outcome,
                "last_probe_ok_at": ok_at}
    candidates = []
    ok_ats = []
    for m in provider.get("models", []):
        if not isinstance(m, dict):
            continue
        stamp = _health_stamp(m)
        if stamp["last_probe_at"] is not None:
            candidates.append(
                (stamp["last_probe_at"], stamp["last_probe_outcome"]))
            if stamp["last_probe_outcome"] == "ok":
                ok_ats.append(stamp["last_probe_at"])
        # Repaired, not raw: a canary-inflated last_verified must
        # not mint fresh provider ok evidence either.
        verified = _repair_probe_claims(m)["last_verified"]
        if isinstance(verified, int) and not isinstance(verified, bool) \
                and verified > 0:
            ok_ats.append(verified)
    ok_at = max(ok_ats) if ok_ats else None
    if candidates:
        at, outcome = max(candidates, key=lambda c: (c[0], c[1] == "ok"))
    else:
        at, outcome = None, None
    if ok_at is not None and (at is None or ok_at > at):
        # An ok verification is itself a probe; the stamp must not
        # claim the last probe predates the last ok.
        at, outcome = ok_at, "ok"
    if outcome not in (None, "ok") and ok_at is not None \
            and at is not None and at - ok_at < 86400:
        # Same is-it-answering rule multi.py stamps by: the latest
        # model stamp being one transient failure 1s after sibling
        # oks (OpenRouter reverify, sweep 50817992912) must not
        # derive a provider failure stamp the audit then rejects;
        # the per-model stamp carries that failure.
        at, outcome = ok_at, "ok"
    return {"last_probe_at": at, "last_probe_outcome": outcome,
            "last_probe_ok_at": ok_at}


def _keyless_endpoint_health(endpoint: dict, models: list,
                             provider: dict | None) -> dict:
    """Endpoint-level status + probe stamp for keyless_endpoints[].

    Live audit 2026-12-22: the Pollinations tombstone (0 working
    models, latest chat probe dead) published with a fresh
    last_verified — verifier stamped it whenever the model-list
    check_url answered, even though no model worked — and no status
    field at all, so the portal rendered it exactly like the live
    Kilo/LLM7 keyless cards and a consumer had to infer "down" from
    models=[] plus the undocumented model_health map. status is
    explicit now (live iff a working model is published), the probe
    stamp comes from the endpoint's own model_health (config-seeded
    endpoints) or its provider entry (adapter endpoints), and a down
    endpoint's last_verified is repaired to its last ok probe (null
    when none is on record), never the check_url-alive stamp.
    """
    candidates = []
    ok_ats = []
    health = endpoint.get("model_health") or {}
    if isinstance(health, dict):
        for h in health.values():
            if not isinstance(h, dict):
                continue
            at, outcome = h.get("last_probe_at"), h.get(
                "last_probe_outcome")
            if isinstance(at, int) and not isinstance(at, bool) \
                    and at > 0 and outcome in _PROBE_OUTCOMES:
                candidates.append((at, outcome))
                if outcome == "ok":
                    ok_ats.append(at)
    if not candidates and provider is not None:
        stamp = _provider_health_stamp(provider)
        if stamp["last_probe_at"] is not None:
            candidates.append(
                (stamp["last_probe_at"], stamp["last_probe_outcome"]))
        if stamp["last_probe_ok_at"] is not None:
            ok_ats.append(stamp["last_probe_ok_at"])
    if not candidates:
        for m in models:
            stamp = _health_stamp(m)
            if stamp["last_probe_at"] is not None:
                candidates.append(
                    (stamp["last_probe_at"], stamp["last_probe_outcome"]))
                if stamp["last_probe_outcome"] == "ok":
                    ok_ats.append(stamp["last_probe_at"])
    if candidates:
        at, outcome = max(candidates, key=lambda c: (c[0], c[1] == "ok"))
    else:
        at, outcome = None, None
    ok_at = max(ok_ats) if ok_ats else None
    if ok_at is not None and (at is None or ok_at > at):
        at, outcome = ok_at, "ok"
    verified = endpoint.get("last_verified")
    if not isinstance(verified, int) or isinstance(verified, bool) \
            or verified <= 0:
        verified = None
    if ok_at is not None:
        # last_verified means "a model last actually worked", which
        # is exactly the last ok probe. The adapter emit path
        # re-stamped it to sweep time whenever models were published
        # (live 2026-12-24: LLM7 last_verified 12.0h after its last
        # ok probe, models reverify on a 24h cadence so most sweeps
        # probe nothing) — same class as the Pollinations check_url
        # stamp fixed 2026-12-22, still live on adapter endpoints.
        verified = ok_at
    elif not models or at is None:
        # Down tombstone, or a stamp with no probe evidence at all:
        # nothing on record ever worked, so nothing is verified.
        verified = ok_at
    elif outcome not in (None, "ok") \
            and verified is not None and at is not None \
            and verified >= at:
        # Models published only inside strike grace after a failed
        # probe: a last_verified at/after that probe claims a
        # success that never happened (Pollinations, 2026-12-23).
        verified = None
    return {"status": "live" if models else "down",
            "last_probe_at": at, "last_probe_outcome": outcome,
            "last_probe_ok_at": ok_at, "last_verified": verified}


def dedupe_identity_notes(notes):
    """Collapse repeated '; '-joined identity-note segments, order kept.

    identity_phase2 runs three canaries; a persistent echo mismatch
    appended the identical note once per canary, so the published
    TokenRouter entry repeated one sentence three times (2026-12-19
    live audit). Repair at publish time so persisted entries heal
    without waiting for their next identity recheck.
    """
    if not isinstance(notes, str):
        return notes
    if not notes:
        return None
    seen: set = set()
    kept = []
    for segment in notes.split(";"):
        segment = segment.strip()
        if segment and segment not in seen:
            seen.add(segment)
            kept.append(segment)
    return "; ".join(kept) or None


_IDENTITY_VALUES = ("verified", "suspect", "unknown")
_ROLE_HINTS = ("chat", "vision", "code")


def _role_hint(entry: dict, fallback: dict | None = None) -> str:
    """Catalog entry's role_hint, else derived from the model id —
    same derivation multi.py stamps on providers_catalog entries, so
    every published copy of a model agrees. Was absent from
    provider_models/keyless entirely (live audit 2026-12-20)."""
    # Stated supports_vision=False beats a stored name-derived
    # "vision" role (live audit 2026-12-22: requesty
    # nemotron-3-nano-omni, vision stated False per-model, role
    # vision from "omni"); repair persisted entries at publish.
    stated_vision = next(
        (source.get("supports_vision") for source in (entry, fallback or {})
         if isinstance(source.get("supports_vision"), bool)), None)
    model_id = entry.get("id") or (fallback or {}).get("id") or ""
    for source in (entry, fallback or {}):
        if source.get("role_hint") in _ROLE_HINTS:
            if source["role_hint"] == "vision" and stated_vision is False:
                return _derive_role_hint(model_id, False)
            return source["role_hint"]
    return _derive_role_hint(model_id, stated_vision)


def _identity_fields(entry: dict, fallback: dict | None = None) -> dict:
    """Identity + probe-counter fields for a Router-read model copy.

    The README contract promises identity on provider_models,
    providers_catalog and keyless models alike, but provider_models
    is built from the persisted OpenRouter records (which never
    carried identity) and keyless models were enriched with health
    only — so Router could not see a suspect identity in the two
    sections it actually reads (live audit 2026-12-20: identity on
    188/188 providers_catalog models, 0/12 provider_models, 0/12
    keyless). Source of truth is the providers_catalog entry;
    `fallback` (the persisted record) only fills fields the entry
    does not state. Missing identity publishes as honest "unknown",
    never absent.
    """
    fallback = fallback or {}

    def pick(field):
        value = entry.get(field)
        return fallback.get(field) if value is None else value

    identity = pick("identity")
    listed = pick("upstream_listed")
    if listed not in (True, False):
        listed = None
    return {
        "identity": identity if identity in _IDENTITY_VALUES else "unknown",
        "identity_checked_at": pick("identity_checked_at"),
        "identity_attempted_at": pick("identity_attempted_at"),
        "identity_phase2_at": pick("identity_phase2_at"),
        "identity_notes": dedupe_identity_notes(pick("identity_notes")),
        "probe_ok": _probe_counters(entry, fallback)[0],
        "probe_total": _probe_counters(entry, fallback)[1],
        "upstream_listed": listed,
        # Paired with upstream_listed, never independent: the stamp
        # is set exactly while the fixed id is observed delisted.
        "upstream_delisted_since": _delisted_since(
            {"upstream_listed": listed,
             "upstream_delisted_since": pick("upstream_delisted_since")}),
    }


def _delisted_since(model: dict, fallback_now: int | None = None):
    """upstream_delisted_since as published: an int exactly while
    upstream_listed is False, else None. Entries persisted before
    the stamp existed repair to fallback_now (the first publish
    that observed them delisted under it) and round-trip from
    there, so the delisting clock never restarts."""
    if model.get("upstream_listed") is not False:
        return None
    since = model.get("upstream_delisted_since")
    if isinstance(since, int) and not isinstance(since, bool) \
            and since > 0:
        return since
    return fallback_now


def canonical_siblings(models: list[dict]) -> dict[str, list[str]]:
    """Map model id -> other ids in the SAME provider list whose
    canonical_id is identical (sorted; [] when the route is unique).

    Live 2026-12-20: BazaarLink publishes both ``beam-contributor``
    (zero-priced, aliases=[reflection/beam-contributor]) and
    ``reflection/beam-contributor:free`` ("Rate-limited free tier")
    — two real routes to one model, same for glyph-cluster and
    nemotron-3.5-lightning (3 pairs / 6 models). Both stay published
    (they may be different quota pools), but a Router fallback walk
    grouping by canonical_id would otherwise try the same model
    twice through the same provider and key, where a quota/auth
    failure on the first route predicts the second. The stamp lets
    the consumer dedupe its walk per provider+canonical without
    Radar deleting a route it cannot prove redundant.
    """
    by_canonical: dict[str, list[str]] = {}
    for m in models:
        if isinstance(m, dict) and isinstance(m.get("id"), str):
            by_canonical.setdefault(
                canonical_model_id(m["id"]), []).append(m["id"])
    return {
        model_id: sorted(other for other in ids if other != model_id)
        for ids in by_canonical.values() for model_id in ids
    }


def daily_free_chain(provider_models: list[dict]) -> list[str]:
    """Ordered OpenRouter fallback chain, alias-deduped.

    A rolling alias (``~z-ai/glm-latest:free``) resolves to the newest
    build of a family whose concrete sibling (``z-ai/glm-5.3:free``)
    is usually already in the chain — live 2026-12-20, 2 of 11 chain
    slots were such aliases, so a fallback walk would try the same
    underlying model twice and the alias copy carries no tier/quality
    (its canonical_id matches no benchmark row). The alias stays in
    provider_models/providers_catalog as a real route; it only leaves
    the chain when a concrete same-vendor sibling of its stem is
    present. An alias with no concrete sibling is the only route to
    that family and stays.

    Order is the fallback walk order, so it ranks by evidence, not by
    the alphabetical provider_models order it used to inherit (live
    2026-12-23: the 1.7B lfm-3 headed the chain and the 550B
    nemotron-3-ultra sat third, purely because "liquid" < "nvidia").
    Proven quality first (quality_score desc); a model with no
    benchmark row ranks behind every proven one, never ahead on a
    guess. Ties and the unproven tail break by success_rate desc,
    then latency_p50_ms asc; unmeasured values rank last within
    their group. The sort is stable, so fully-unmeasured models keep
    provider_models order and the chain stays deterministic.
    """
    def parts(model_id: str) -> tuple[str, str]:
        vendor, _, model = model_id.lstrip("~").partition("/")
        return vendor, model.removesuffix(":free")

    def rank(m: dict) -> tuple:
        quality = m.get("quality_score")
        success = m.get("success_rate")
        latency = m.get("latency_p50_ms")
        return (
            quality is None,
            -quality if isinstance(quality, (int, float)) else 0,
            success is None,
            -success if isinstance(success, (int, float)) else 0,
            latency is None,
            latency if isinstance(latency, (int, float)) else 0,
        )

    concrete = [parts(m["id"]) for m in provider_models
                if not is_alias_id(m.get("id") or "")]
    kept = []
    for m in provider_models:
        model_id = m["id"]
        if is_alias_id(model_id):
            vendor, model = parts(model_id)
            stem = model.removesuffix("-latest")
            if stem != model and any(
                    v == vendor and (c == stem or c.startswith(stem + "-"))
                    for v, c in concrete):
                continue
        kept.append(m)
    kept.sort(key=rank)
    return [f"openrouter/{m['id']}" for m in kept]


def public_base_url(url) -> str:
    """Base URL as published: account segments stay templated.

    Repairs entries persisted while multi.py filled Radar's own
    Cloudflare account id into the published URL (2026-12-21 audit);
    the consumer substitutes their own account id for ``{account}``.
    """
    if not isinstance(url, str):
        return ""
    return re.sub(r"/accounts/[0-9a-f]{32}(?=/|$)",
                  "/accounts/{account}", url)


def _access_section(provider: dict) -> str:
    """The one default every publisher path shares. write_catalog
    used to stamp access_section="truly_free" on the provider while
    deriving model free=False from the missing value, publishing a
    provider that contradicted its own models."""
    return provider.get("access_section") or "truly_free"


def audit_catalog(out: dict) -> list[str]:
    """Hard invariants of the published catalog; [] means publishable.

    Checked on the exact object about to be written, so a corrupted
    sweep fails (and alerts) instead of replacing the last good
    catalog. Soft gaps (unknown context/tools, zero-model providers
    awaiting keys) are honest states, not audit failures.
    """
    problems: list[str] = []

    def check_base_url(where: str, url) -> None:
        # A published base_url is a template for the consumer's own
        # account. Radar's own account id filled into it (Cloudflare
        # accounts/<32-hex>, 2026-12-21 audit) both leaks the id and
        # hands every consumer a URL their token cannot call; a
        # credential in the query string is the same class of leak.
        if url is None:
            # PUBLIC_STRIP_ROUTER_FEED intentionally omits base_url.
            return
        if not isinstance(url, str) or not url:
            problems.append(f"{where}: missing base_url")
            return
        if re.search(r"/accounts/[0-9a-f]{32}(/|$)", url):
            problems.append(
                f"{where}: base_url carries a concrete account id; "
                f"publish the {{account}} template instead")
        if re.search(r"[?&](api[_-]?key|token|secret|password)=",
                     url, re.IGNORECASE):
            problems.append(
                f"{where}: base_url carries a credential parameter")

    def check_model(where: str, m: dict,
                    access_section: str | None = None,
                    openrouter: bool = False) -> None:
        if non_chat_family(m.get("id") or ""):
            problems.append(f"{where}: non-chat family model published")
        if not isinstance(m.get("canonical_id"), str) or not m["canonical_id"]:
            problems.append(f"{where}: missing canonical_id")
        elif m["canonical_id"] != canonical_model_id(m.get("id") or ""):
            # A stale spelling (glm-4.7-flash next to glm-4-7-flash)
            # splits one model into two Router combo groups.
            problems.append(
                f"{where}: canonical_id {m['canonical_id']!r} != "
                f"canonical_model_id(id)")
        free, price = m.get("free"), m.get("price_micros")
        if free is True and price != 0:
            problems.append(f"{where}: free but price_micros={price!r}")
        if free is False and price is not None:
            problems.append(f"{where}: not free but price_micros={price!r}")
        # Billing must not contradict the provider's access_section:
        # Cline published credits_only (free promos are IDE/CLI only,
        # API use is pay-as-you-go credits) while every model claimed
        # billing free_tier/no-card/no-deposit, so Router and the
        # portal's free-credits filter read the opposite of the
        # section (live audit 2026-12-21). Stated contradictions are
        # hard failures; honest nulls (unpublished card/deposit) pass.
        if access_section in ("truly_free", "card_or_deposit",
                              "credits_only") \
                and isinstance(free, bool) \
                and free != (access_section == "truly_free"):
            problems.append(
                f"{where}: free={free!r} contradicts access_section "
                f"{access_section!r}")
        billing = m.get("billing")
        if billing is not None:
            if not isinstance(billing, dict):
                problems.append(f"{where}: billing not a dict")
            else:
                offer = billing.get("offer_type")
                if offer not in (None, "free_tier", "free_credits",
                                 "discount", "trial"):
                    problems.append(
                        f"{where}: bad billing.offer_type={offer!r}")
                for field in ("requires_card", "requires_deposit"):
                    if billing.get(field) not in (True, False, None):
                        problems.append(
                            f"{where}: bad billing.{field}="
                            f"{billing.get(field)!r}")
                if access_section == "truly_free" and (
                        offer in ("free_credits", "discount", "trial")
                        or billing.get("requires_card") is True
                        or billing.get("requires_deposit") is True):
                    problems.append(
                        f"{where}: billing {billing!r} contradicts "
                        f"access_section 'truly_free'")
                elif access_section == "credits_only" and offer not in (
                        None, "free_credits"):
                    problems.append(
                        f"{where}: billing.offer_type={offer!r} "
                        f"contradicts access_section 'credits_only'")
                elif access_section == "card_or_deposit" and (
                        billing.get("requires_card") is False
                        and billing.get("requires_deposit") is False):
                    problems.append(
                        f"{where}: billing no-card/no-deposit "
                        f"contradicts access_section 'card_or_deposit'")
                # OpenRouter :free billing is docs-verified
                # no-card/no-deposit (config.OPENROUTER_FREE_BILLING);
                # a null there is not an honest unknown, it drops the
                # model from every no-card filter (2026-12-22 audit:
                # all 10 OpenRouter models null/null).
                if openrouter and (
                        billing.get("requires_card") is not False
                        or billing.get("requires_deposit") is not False):
                    problems.append(
                        f"{where}: OpenRouter billing "
                        f"requires_card={billing.get('requires_card')!r} "
                        f"requires_deposit="
                        f"{billing.get('requires_deposit')!r} "
                        f"!= docs no-card/no-deposit")
        context = m.get("context_length", 0)
        if not isinstance(context, int) or isinstance(context, bool) \
                or context < 0:
            problems.append(f"{where}: bad context_length={context!r}")
        for field in ("supports_tools", "supports_vision",
                      "upstream_listed"):
            if m.get(field) not in (True, False, None):
                problems.append(f"{where}: bad {field}={m.get(field)!r}")
        # Delisting age is paired evidence: set exactly while the
        # fixed id is observed delisted (typhoon v2.1 / SEA-LION
        # Llama published upstream_listed=False with no age on the
        # delisting, 2026-12-24 audit), absent never — presence is
        # contract in every section like identity_phase2_at.
        if "upstream_delisted_since" not in m:
            problems.append(f"{where}: upstream_delisted_since absent")
        delisted_since = m.get("upstream_delisted_since")
        if delisted_since is not None and (
                not isinstance(delisted_since, int)
                or isinstance(delisted_since, bool)
                or delisted_since <= 0):
            problems.append(
                f"{where}: bad upstream_delisted_since="
                f"{delisted_since!r}")
        elif (m.get("upstream_listed") is False) != (
                delisted_since is not None):
            problems.append(
                f"{where}: upstream_delisted_since "
                f"{delisted_since!r} unpaired with upstream_listed="
                f"{m.get('upstream_listed')!r}")
        for rating, source in (("quality_score", "quality_source"),
                               ("coding_rating", "coding_source"),
                               ("webdev_rating", "webdev_source")):
            if m.get(rating) is not None and not m.get(source):
                problems.append(f"{where}: {rating} without {source}")
        # quality_score is an Elo expected score in (0, 1) and tier
        # is its band; the portal now renders the number on the tier
        # badge, so an out-of-range score or a tier claiming a band
        # with no score/source behind it must never publish.
        score = m.get("quality_score")
        if score is not None and (not isinstance(score, (int, float))
                                  or isinstance(score, bool)
                                  or not 0 < score < 1):
            problems.append(f"{where}: bad quality_score={score!r}")
        if m.get("tier") not in ("strong", "standard", "weak", None):
            problems.append(f"{where}: bad tier={m.get('tier')!r}")
        elif m.get("tier") and score is None:
            problems.append(f"{where}: tier without quality_score")
        if score is not None and not m.get("tier"):
            problems.append(f"{where}: quality_score without tier")
        for rating in ("coding_rating", "webdev_rating"):
            value = m.get(rating)
            if value is not None and (
                    not isinstance(value, (int, float))
                    or isinstance(value, bool) or value <= 0):
                problems.append(f"{where}: bad {rating}={value!r}")
        probe_at, outcome = m.get("last_probe_at"), m.get("last_probe_outcome")
        if outcome not in _PROBE_OUTCOMES + (None,):
            problems.append(f"{where}: bad last_probe_outcome={outcome!r}")
        if probe_at is not None and (not isinstance(probe_at, int)
                                     or isinstance(probe_at, bool)
                                     or probe_at <= 0):
            problems.append(f"{where}: bad last_probe_at={probe_at!r}")
        if (outcome is None) != (probe_at is None):
            problems.append(f"{where}: unpaired health stamp "
                            f"{probe_at!r}/{outcome!r}")
        summary, tools = m.get("summary"), m.get("supports_tools")
        if isinstance(summary, str) and isinstance(tools, bool):
            if ("tools: yes" in summary) != tools and "tools:" in summary:
                problems.append(f"{where}: summary tools clause stale")
        notes = m.get("identity_notes")
        if isinstance(notes, str) and notes:
            segments = [s.strip() for s in notes.split(";") if s.strip()]
            if len(segments) != len(set(segments)):
                problems.append(f"{where}: duplicate identity_notes segment")
        # Identity is part of the published contract in every section;
        # absent is a build bug, "unknown" is the honest unprobed state.
        if m.get("identity") not in _IDENTITY_VALUES:
            problems.append(f"{where}: bad identity={m.get('identity')!r}")
        # A conclusive identity run (checked == attempted) is real chat
        # probes that answered: health must carry that evidence, not a
        # stamp from days earlier (identity evidence was discarded
        # until 2026-12-21; TokenRouter published last_verified 8.9d
        # old with no health stamp while attempts ran daily).
        checked, attempted = (m.get("identity_checked_at"),
                              m.get("identity_attempted_at"))
        if isinstance(checked, int) and checked == attempted and (
                not isinstance(probe_at, int) or probe_at < checked - 3600):
            problems.append(
                f"{where}: conclusive identity at {checked} without "
                f"health stamp (last_probe_at={probe_at!r})")
        # identity_phase2_at is the last CONCLUSIVE Phase 2 canary
        # run; presence is contract in every section (null = never
        # conclusively checked, the honest state for Tier A and for
        # gateway models Phase 1 alone has verified — Phase 1
        # re-stamps checked_at on every ok probe, which is exactly
        # why the weekly Phase 2 cadence keys on this field instead,
        # 2026-12-23). A conclusive run stamps attempted_at with the
        # same now, so phase2_at can never be after the last attempt,
        # and its chat calls fold into health like any probe.
        if "identity_phase2_at" not in m:
            problems.append(f"{where}: identity_phase2_at absent")
        phase2_at = m.get("identity_phase2_at")
        if phase2_at is not None and (
                not isinstance(phase2_at, int)
                or isinstance(phase2_at, bool) or phase2_at <= 0):
            problems.append(
                f"{where}: bad identity_phase2_at={phase2_at!r}")
        elif isinstance(phase2_at, int) and (
                not isinstance(attempted, int)
                or phase2_at > attempted):
            problems.append(
                f"{where}: identity_phase2_at {phase2_at} after last "
                f"identity attempt {attempted!r}")
        elif isinstance(phase2_at, int) and (
                not isinstance(probe_at, int)
                or probe_at < phase2_at - 3600):
            problems.append(
                f"{where}: conclusive Phase 2 at {phase2_at} without "
                f"health stamp (last_probe_at={probe_at!r})")
        # last_verified is probe evidence: every ok probe stamps it
        # together with last_probe_at, so it can never be newer than
        # the last probe, and a verified identity checked exactly at
        # last_verified with no probe stamp and no counters is the
        # canary rebuild's blanket stamp (cloudflare 21 + gemini 3
        # unprobed models, 2026-12-21 live audit) — _repair_probe_claims
        # heals persisted entries, this keeps the shape from returning.
        verified = m.get("last_verified")
        if verified is not None and (not isinstance(verified, int)
                                     or isinstance(verified, bool)
                                     or verified <= 0):
            problems.append(f"{where}: bad last_verified={verified!r}")
        elif isinstance(verified, int) and isinstance(probe_at, int) \
                and verified > probe_at:
            problems.append(
                f"{where}: last_verified {verified} after last probe "
                f"{probe_at}")
        elif isinstance(verified, int) and isinstance(probe_at, int) \
                and verified == probe_at and outcome != "ok" \
                and not int(m.get("probe_ok") or 0):
            problems.append(
                f"{where}: last_verified {verified} stamped by a "
                f"{outcome} probe with no ok probe ever")
        elif isinstance(verified, int) and probe_at is None \
                and not int(m.get("probe_total") or 0) \
                and m.get("identity") == "verified" \
                and checked == verified:
            problems.append(
                f"{where}: verified identity at {verified} with no "
                f"probe evidence (canary blanket stamp)")
        if m.get("role_hint") not in ("chat", "vision", "code"):
            problems.append(f"{where}: bad role_hint={m.get('role_hint')!r}")
        elif m.get("role_hint") == "vision" \
                and m.get("supports_vision") is False:
            problems.append(
                f"{where}: role_hint vision contradicts stated "
                f"supports_vision=False")
        limits = m.get("limits")
        if limits is not None:
            if not isinstance(limits, dict):
                problems.append(f"{where}: limits not a dict")
            else:
                for field in ("rpm", "rph", "rpd", "rpw", "rpmo", "tpm",
                              "tpd", "tpw", "tpmo", "concurrency",
                              "grant_tokens_total"):
                    value = limits.get(field)
                    if value is not None and (
                            not isinstance(value, int)
                            or isinstance(value, bool) or value < 0):
                        problems.append(
                            f"{where}: bad limits.{field}={value!r}")
                note = limits.get("limit_note")
                if note is not None and not isinstance(note, str):
                    problems.append(f"{where}: bad limits.limit_note")
                # Closed enums, same as audit_feed: an out-of-enum
                # basis/source renders as nothing on the portal, so
                # it must fail here rather than publish unreadable.
                if limits.get("limit_basis") is not None \
                        and limits.get("limit_basis") not in (
                            "requests", "tokens", "both", "credits",
                            "unknown"):
                    problems.append(
                        f"{where}: bad limits.limit_basis="
                        f"{limits.get('limit_basis')!r}")
                if limits.get("limit_source") is not None \
                        and limits.get("limit_source") not in (
                            "docs", "reported", "measured"):
                    problems.append(
                        f"{where}: bad limits.limit_source="
                        f"{limits.get('limit_source')!r}")
                # A limit_source must source something: "measured"
                # with every numeric null claims probe headers gave
                # numbers that are not there (live 2026-12-23: zai,
                # llm7 x2, tokenrouter, re-stamped every sweep by
                # the stated refresh), and any source over an empty
                # record (no numeric/note/reset, basis unknown) is
                # provenance for nothing. normalize_limits drops
                # both shapes; this keeps them from returning.
                source = limits.get("limit_source")
                if source is not None:
                    has_numeric = any(
                        isinstance(limits.get(field), int)
                        and not isinstance(limits.get(field), bool)
                        for field in ("rpm", "rph", "rpd", "rpw",
                                      "rpmo", "tpm", "tpd", "tpw",
                                      "tpmo", "concurrency",
                                      "grant_tokens_total"))
                    if source == "measured" and not has_numeric:
                        problems.append(
                            f"{where}: limits.limit_source=measured "
                            f"with no numeric limit")
                    elif not has_numeric and not note \
                            and not limits.get("reset_window") \
                            and limits.get("limit_basis") in (
                                None, "unknown"):
                        problems.append(
                            f"{where}: limits.limit_source={source!r} "
                            f"sources an empty limits record")
        if m.get("is_alias") is not is_alias_id(m.get("id") or ""):
            problems.append(f"{where}: is_alias={m.get('is_alias')!r} "
                            f"disagrees with id")
        siblings = m.get("canonical_siblings")
        if not isinstance(siblings, list) or siblings != sorted(siblings) \
                or len(siblings) != len(set(siblings)) \
                or m.get("id") in siblings \
                or not all(isinstance(s, str) and s for s in siblings):
            problems.append(
                f"{where}: bad canonical_siblings={siblings!r}")
        ok, total = m.get("probe_ok"), m.get("probe_total")
        # Presence is contract in every model section (README);
        # absent counters/latency window is a build bug, 0/[]/null
        # is the honest never-measured state. A new OpenRouter deal
        # once published without latency_samples/latency_measured_at
        # keys at all (live audit 2026-12-21).
        if not isinstance(ok, int) or isinstance(ok, bool) \
                or not isinstance(total, int) \
                or isinstance(total, bool) \
                or not (0 <= ok <= total):
            problems.append(f"{where}: probe counters {ok!r}/{total!r}")
        elif outcome == "ok" and not (ok >= 1 and total >= 1):
            # An ok stamp beside 0/0 counters: the probe happened
            # but its evidence was discarded (Pollinations keyless
            # chat probe, 2026-12-23) — success_rate published null
            # next to a proven ok. _probe_counters seeds the honest
            # minimum at publish; this keeps the shape from returning.
            problems.append(
                f"{where}: ok probe stamp with counters {ok}/{total}")
        if "latency_measured_at" not in m or (
                m["latency_measured_at"] is not None and (
                    not isinstance(m["latency_measured_at"], int)
                    or isinstance(m["latency_measured_at"], bool)
                    or m["latency_measured_at"] <= 0)):
            problems.append(
                f"{where}: bad latency_measured_at="
                f"{m.get('latency_measured_at')!r}")
        _samples = m.get("latency_samples")
        if not isinstance(_samples, list) or not all(
                isinstance(s, (int, float))
                and not isinstance(s, bool) for s in _samples):
            problems.append(
                f"{where}: bad latency_samples={_samples!r}")
        rate = m.get("success_rate")
        if rate is not None and not (isinstance(rate, (int, float))
                                     and 0 <= rate <= 1):
            problems.append(f"{where}: bad success_rate={rate!r}")
        # samples counts the rolling window, or the single latency_ms
        # fallback when the window is empty — so it may exceed
        # len(latency_samples) by that one, never fall below it.
        samples = m.get("latency_samples")
        if isinstance(samples, list) and isinstance(m.get("samples"), int) \
                and not isinstance(m.get("samples"), bool) \
                and not len(samples) <= m["samples"] <= len(samples) + 1:
            # Upper bound too (2026-12-27): _probe_stats derives
            # samples from the window (or the one latency_ms
            # fallback), so a larger count claims p50 evidence the
            # published window does not contain -- the portal now
            # badges the count, it must never overstate it.
            problems.append(f"{where}: samples={m['samples']} but "
                            f"{len(samples)} latency_samples")
        if (m.get("latency_p50_ms") is None) != (m.get("samples") in (0, None)) \
                and "latency_p50_ms" in m:
            problems.append(f"{where}: latency_p50_ms/samples unpaired "
                            f"{m.get('latency_p50_ms')!r}/{m.get('samples')!r}")

    seen: set = set()
    _pm_siblings = canonical_siblings(out.get("provider_models", []))
    for m in out.get("provider_models", []):
        if m.get("id") in seen:
            problems.append(f"provider_models: duplicate {m.get('id')}")
        seen.add(m.get("id"))
        check_model(f"provider_models/{m.get('id')}", m,
                    "truly_free", openrouter=True)
        if m.get("canonical_siblings") != _pm_siblings.get(m.get("id"), []):
            problems.append(
                f"provider_models/{m.get('id')}: canonical_siblings "
                f"{m.get('canonical_siblings')!r} != recomputed "
                f"{_pm_siblings.get(m.get('id'), [])!r}")
    # Legacy providers[] is the RemoteCatalog view Router syncs from;
    # it must mirror provider_models exactly (id/context/tools/role),
    # or Router routes on different facts than every other section
    # publishes (vision models labelled "chat", 2026-12-21).
    _pm_by_id = {m.get("id"): m for m in out.get("provider_models", [])}
    _legacy = out.get("providers", [])
    if _pm_by_id and (len(_legacy) != 1
                      or _legacy[0].get("id") != "openrouter"):
        problems.append("providers[] is not the single openrouter view")
    _legacy_ids = []
    for provider in _legacy:
        check_base_url(f"providers/{provider.get('id')}",
                       provider.get("base_url"))
        for m in provider.get("models", []):
            _legacy_ids.append(m.get("id"))
            if non_chat_family(m.get("id") or ""):
                problems.append(
                    f"providers/{m.get('id')}: non-chat family model "
                    f"published")
            entry = _pm_by_id.get(m.get("id"))
            if entry is None:
                problems.append(
                    f"providers/{m.get('id')}: not in provider_models")
                continue
            if m.get("context") != entry.get("context_length", 0):
                problems.append(
                    f"providers/{m.get('id')}: context "
                    f"{m.get('context')!r} != provider_models "
                    f"{entry.get('context_length', 0)!r}")
            if m.get("supports_tools") is not bool(
                    entry.get("supports_tools")):
                problems.append(
                    f"providers/{m.get('id')}: supports_tools "
                    f"{m.get('supports_tools')!r} != provider_models "
                    f"{entry.get('supports_tools')!r}")
            if m.get("role_hint") != entry.get("role_hint"):
                problems.append(
                    f"providers/{m.get('id')}: role_hint "
                    f"{m.get('role_hint')!r} != provider_models "
                    f"{entry.get('role_hint')!r}")
    if sorted(_legacy_ids) != sorted(_pm_by_id):
        problems.append("providers[] model set != provider_models set")
    chain = daily_free_chain(out.get("provider_models", []))
    if out.get("daily_free_chain") != chain:
        problems.append("daily_free_chain does not match provider_models "
                        "(alias-deduped)")
    _catalog_entry = {}
    for provider in out.get("providers_catalog", []):
        for m in provider.get("models", []):
            _catalog_entry[(provider.get("provider_id"),
                            m.get("id"))] = m
    for endpoint in out.get("keyless_endpoints", []):
        check_base_url(f"keyless/{endpoint.get('name')}",
                       endpoint.get("base_url"))
        # Internal probe state never publishes (live 2026-12-30:
        # Pollinations carried model_health/model_metadata in the
        # published catalog; the evidence belongs on the model
        # copies, the accumulation in state/seen.json).
        for field in _KEYLESS_INTERNAL_FIELDS:
            if field in endpoint:
                problems.append(
                    f"keyless/{endpoint.get('name')}: internal "
                    f"{field} published")
        # Endpoint status/stamp is contract: a down tombstone (0
        # working models, latest probe dead) once published with a
        # fresh last_verified and no status, indistinguishable from a
        # live endpoint (Pollinations, 2026-12-22).
        e_models = endpoint.get("models") or []
        e_status = endpoint.get("status")
        if e_status not in ("live", "down"):
            problems.append(
                f"keyless/{endpoint.get('name')}: bad status="
                f"{e_status!r}")
        elif (e_status == "live") != bool(e_models):
            problems.append(
                f"keyless/{endpoint.get('name')}: status={e_status} "
                f"with {len(e_models)} models")
        for field in ("last_probe_at", "last_probe_outcome",
                      "last_probe_ok_at", "last_verified"):
            if field not in endpoint:
                problems.append(
                    f"keyless/{endpoint.get('name')}: missing {field}")
        e_at = endpoint.get("last_probe_at")
        e_outcome = endpoint.get("last_probe_outcome")
        e_ok_at = endpoint.get("last_probe_ok_at")
        e_verified = endpoint.get("last_verified")
        if (e_at is None) != (e_outcome is None) or e_outcome not in (
                None,) + _PROBE_OUTCOMES:
            problems.append(
                f"keyless/{endpoint.get('name')}: unpaired probe stamp "
                f"{e_at!r}/{e_outcome!r}")
        for field, value in (("last_probe_at", e_at),
                             ("last_probe_ok_at", e_ok_at),
                             ("last_verified", e_verified)):
            if value is not None and (
                    not isinstance(value, int)
                    or isinstance(value, bool) or value <= 0):
                problems.append(
                    f"keyless/{endpoint.get('name')}: bad {field}="
                    f"{value!r}")
        if isinstance(e_ok_at, int) and isinstance(e_at, int) \
                and e_ok_at > e_at:
            problems.append(
                f"keyless/{endpoint.get('name')}: last_probe_ok_at "
                f"after last_probe_at")
        if e_ok_at is None and e_outcome not in (None, "ok") \
                and isinstance(e_verified, int) \
                and isinstance(e_at, int) and e_verified >= e_at:
            problems.append(
                f"keyless/{endpoint.get('name')}: last_verified="
                f"{e_verified!r} at/after {e_outcome} probe with no "
                f"ok probe ever")
        if e_status == "down" and e_verified != e_ok_at:
            problems.append(
                f"keyless/{endpoint.get('name')}: down endpoint "
                f"last_verified={e_verified!r} != last ok probe "
                f"{e_ok_at!r}")
        if isinstance(e_ok_at, int) and e_verified != e_ok_at:
            # Live too, not only down: last_verified is the last ok
            # probe by definition; a fresher stamp claims a success
            # no probe recorded (LLM7 +12.0h, 2026-12-24).
            problems.append(
                f"keyless/{endpoint.get('name')}: last_verified="
                f"{e_verified!r} != last ok probe {e_ok_at!r}")
        if e_ok_at is None and e_at is None \
                and isinstance(e_verified, int):
            problems.append(
                f"keyless/{endpoint.get('name')}: last_verified="
                f"{e_verified!r} with no probe evidence")
        for m in endpoint.get("models", []):
            check_model(f"keyless/{endpoint.get('name')}/{m.get('id')}",
                        m, "truly_free")
            # A keyless copy must carry its OWN provider's evidence;
            # borrowing another provider's identity/latency for the
            # same model id is how a suspect route published as
            # verified (kilo flint-latest, 2026-12-20).
            entry = _catalog_entry.get(
                (endpoint.get("provider_id"), m.get("id")))
            if entry is not None:
                if m.get("canonical_siblings") != \
                        entry.get("canonical_siblings"):
                    problems.append(
                        f"keyless/{endpoint.get('name')}/{m.get('id')}: "
                        f"canonical_siblings "
                        f"{m.get('canonical_siblings')!r} != "
                        f"{endpoint.get('provider_id')} entry "
                        f"{entry.get('canonical_siblings')!r}")
                for field in ("identity", "identity_checked_at",
                              "identity_attempted_at",
                              "identity_phase2_at", "last_verified",
                              "latency_ms", "latency_measured_at",
                              "latency_samples", "context_length",
                              "category", "billing", "tiers", "limits",
                              "added_at"):
                    if m.get(field) != entry.get(field):
                        problems.append(
                            f"keyless/{endpoint.get('name')}/"
                            f"{m.get('id')}: {field} {m.get(field)!r} "
                            f"!= {endpoint.get('provider_id')} entry "
                            f"{entry.get(field)!r}")
    # The catalog's internal "now": the newest discovery/probe stamp
    # anywhere in it. Audit invariants stay relative to the catalog
    # itself, never the wall clock (a round-tripped old catalog is a
    # migration state, not corruption; in production some provider
    # stamps within the sweep, so internal now tracks generated_at).
    _stamps = []
    for _p in out.get("providers_catalog", []):
        if not isinstance(_p, dict):
            continue
        _stamps += [_p.get("last_discovery_at"), _p.get("last_probe_at"),
                    _p.get("last_probe_ok_at")]
        _stamps += [m.get("last_verified") for m in _p.get("models") or []
                    if isinstance(m, dict)]
    catalog_now = max((t for t in _stamps
                       if isinstance(t, int) and not isinstance(t, bool)),
                      default=None)
    provider_ids: set = set()
    for provider in out.get("providers_catalog", []):
        pid = provider.get("provider_id")
        if pid in provider_ids:
            problems.append(f"providers_catalog: duplicate provider {pid}")
        provider_ids.add(pid)
        check_base_url(f"{pid}", provider.get("base_url"))
        # The wire at base_url is contract: stated on every live
        # provider (2026-12-27: 33 openai_compat, 1
        # cloudflare_workers_ai) but documented and rendered
        # nowhere, so a consumer could assume every base_url speaks
        # OpenAI-compatible. Present-but-blank must fail the sweep
        # instead of silently reverting to that assumption; absent
        # is the PUBLIC_STRIP_ROUTER_FEED shape (routing internals
        # omitted on purpose, like base_url above), and
        # write_catalog always stamps it otherwise.
        if "wire_format" in provider:
            wire_format = provider.get("wire_format")
            if not isinstance(wire_format, str) or not wire_format:
                problems.append(
                    f"{pid}: bad wire_format={wire_format!r}")
        # Trust tier and key requirement are stated verdicts the
        # portal badges and sorts by (live 2026-12-27: A 14 / B 19 /
        # C 1, key required 31 / keyless 3); a present-but-invalid
        # value would badge/sort as a guess (the portal once
        # defaulted an unstated tier to "TIER B"). Present-but-bad
        # fails; absent stays the strip/fixture shape, and
        # write_catalog always stamps both on the published object.
        if "trust_tier" in provider and provider.get(
                "trust_tier") not in ("A", "B", "C"):
            problems.append(
                f"{pid}: bad trust_tier="
                f"{provider.get('trust_tier')!r}")
        if "requires_key" in provider and not isinstance(
                provider.get("requires_key"), bool):
            problems.append(
                f"{pid}: bad requires_key="
                f"{provider.get('requires_key')!r}")
        # Present-but-bad is a failure; write_catalog always stamps
        # the section on the object actually published.
        if provider.get("access_section") not in (
                None, "truly_free", "card_or_deposit", "credits_only"):
            problems.append(
                f"{pid}: bad access_section="
                f"{provider.get('access_section')!r}")
        if provider.get("verification_status") not in (
                "live_probed", "catalog_listed", "stale"):
            problems.append(
                f"{pid}: bad verification_status="
                f"{provider.get('verification_status')!r}")
        discovery_at = provider.get("last_discovery_at")
        if discovery_at is not None and (
                not isinstance(discovery_at, int)
                or isinstance(discovery_at, bool) or discovery_at <= 0):
            problems.append(
                f"{pid}: bad last_discovery_at={discovery_at!r}")
        # Stale means the models were cleared; publishing models under
        # a stale status, or past 7d without discovery AND without a
        # fresh ok probe, is the fixed-set false-freshness shape
        # (Atria stamped fresh on a 410 API, 2026-12-24) reaching the
        # catalog. Fresh ok-probe evidence legitimately keeps models
        # while the discovery stamp ages (catalog endpoint dead, chat
        # alive), so both signals must be quiet to flag.
        provider_models = provider.get("models") or []
        if provider.get("verification_status") == "stale" \
                and provider_models:
            problems.append(
                f"{pid}: stale provider still publishes "
                f"{len(provider_models)} models")
        if isinstance(discovery_at, int) \
                and catalog_now is not None \
                and catalog_now - discovery_at > 7 * 86400:
            ok_evidence = [provider.get("last_probe_ok_at")]
            ok_evidence += [m.get("last_verified")
                            for m in provider_models
                            if isinstance(m, dict)]
            if not any(isinstance(t, int) and not isinstance(t, bool)
                       and catalog_now - t <= 7 * 86400
                       for t in ok_evidence):
                if provider_models:
                    problems.append(
                        f"{pid}: {len(provider_models)} models published "
                        f"with discovery {catalog_now - discovery_at}s old "
                        f"and no ok probe in 7d (stale expiry missed)")
                elif provider.get("verification_status") != "stale":
                    # Models already cleared but the status went back
                    # to live_probed/catalog_listed: stale must stick
                    # until discovery or an ok probe recovers
                    # (TokenRouter, 2026-12-24 live audit).
                    problems.append(
                        f"{pid}: zero models with discovery "
                        f"{catalog_now - discovery_at}s old and no ok "
                        f"probe in 7d but verification_status="
                        f"{provider.get('verification_status')!r}, "
                        f"not stale")
        if provider.get("verification_status") == "stale" \
                and catalog_now is not None:
            ok_evidence = [provider.get("last_probe_ok_at")]
            ok_evidence += [m.get("last_verified")
                            for m in provider_models
                            if isinstance(m, dict)]
            fresh = isinstance(discovery_at, int) \
                and catalog_now - discovery_at <= 7 * 86400
            fresh = fresh or any(
                isinstance(t, int) and not isinstance(t, bool)
                and catalog_now - t <= 7 * 86400 for t in ok_evidence)
            if fresh:
                problems.append(
                    f"{pid}: stale but discovery/ok probe is fresh "
                    f"(recovery not reflected)")
        # Provider health stamp is contract on every entry; absent is
        # a build bug, null is the honest never-probed state.
        for field in ("last_probe_at", "last_probe_outcome",
                      "last_probe_ok_at"):
            if field not in provider:
                problems.append(f"{pid}: missing {field}")
        p_at = provider.get("last_probe_at")
        p_outcome = provider.get("last_probe_outcome")
        p_ok_at = provider.get("last_probe_ok_at")
        if p_outcome not in _PROVIDER_PROBE_OUTCOMES + (None,):
            problems.append(
                f"{pid}: bad provider last_probe_outcome={p_outcome!r}")
        for field, value in (("last_probe_at", p_at),
                             ("last_probe_ok_at", p_ok_at)):
            if value is not None and (
                    not isinstance(value, int)
                    or isinstance(value, bool) or value <= 0):
                problems.append(f"{pid}: bad provider {field}={value!r}")
        if (p_outcome is None) != (p_at is None):
            problems.append(
                f"{pid}: unpaired provider health stamp "
                f"{p_at!r}/{p_outcome!r}")
        if isinstance(p_at, int) and isinstance(p_ok_at, int) \
                and p_ok_at > p_at:
            problems.append(
                f"{pid}: provider last_probe_ok_at {p_ok_at} after "
                f"last_probe_at {p_at}")
        if _pending_failure_stamp(provider):
            problems.append(
                f"{pid}: provider stamp {p_outcome} at {p_at} is a "
                f"failure contradicted by ok evidence "
                f"at {p_ok_at}")
        # live_probed means a model answered a real probe; zero ok
        # evidence anywhere (provider stamp included, models or none)
        # is a catalog listing wearing a live badge (Cerebras/Dahl
        # with models, 2026-12-23; cerebras/novita/bai/dahl/
        # orcarouter with none, 2026-12-24).
        if provider.get("verification_status") == "live_probed" \
                and not isinstance(p_ok_at, int) and not any(
                    (m.get("probe_ok") or 0) > 0
                    or m.get("last_probe_outcome") == "ok"
                    or m.get("last_verified")
                    for m in provider_models if isinstance(m, dict)):
            problems.append(
                f"{pid}: live_probed with no ok probe evidence")
        model_ids: set = set()
        _siblings = canonical_siblings(provider.get("models", []))
        for m in provider.get("models", []):
            if m.get("id") in model_ids:
                problems.append(f"{pid}: duplicate model {m.get('id')}")
            model_ids.add(m.get("id"))
            check_model(f"{pid}/{m.get('id')}", m,
                        provider.get("access_section"),
                        openrouter=(pid == "openrouter"))
            if m.get("canonical_siblings") != _siblings.get(m.get("id"), []):
                problems.append(
                    f"{pid}/{m.get('id')}: canonical_siblings "
                    f"{m.get('canonical_siblings')!r} != recomputed "
                    f"{_siblings.get(m.get('id'), [])!r}")
    # Benchmark fields are canonical-keyed (quality_for), so every
    # published copy of one canonical model must agree; a split means
    # one section was built from a stale quality table.
    canonical_fields: dict = {}
    sections = [out.get("provider_models", [])]
    sections += [e.get("models", []) for e in out.get("keyless_endpoints", [])]
    sections += [p.get("models", []) for p in out.get("providers_catalog", [])]
    for section in sections:
        for m in section:
            cid = m.get("canonical_id")
            if not cid:
                continue
            seen_fields = canonical_fields.setdefault(cid, {})
            for field in ("tier", "quality_score", "coding_rating",
                          "webdev_rating"):
                value = m.get(field)
                if value is None:
                    continue
                if field in seen_fields and seen_fields[field] != value:
                    problems.append(
                        f"canonical {cid}: {field} {seen_fields[field]!r} "
                        f"vs {value!r}")
                seen_fields[field] = value
    # Infra entries drive the Vibe Agent on/off button: a bad wake
    # mechanism or quota kind would make the app promise a wake it
    # cannot perform, so the section is hard-checked like the models.
    infra_ids: set = set()
    infra_ranks: set = set()
    for entry in out.get("infra_catalog", []):
        iid = entry.get("id")
        if not iid or iid in infra_ids:
            problems.append(f"infra: duplicate/missing id {iid!r}")
        infra_ids.add(iid)
        rank = entry.get("rank")
        if not isinstance(rank, int) or isinstance(rank, bool) \
                or rank in infra_ranks:
            problems.append(f"infra {iid}: bad/duplicate rank {rank!r}")
        infra_ranks.add(rank)
        if entry.get("wake_mechanism") not in (*WAKE_MECHANISMS, None):
            problems.append(
                f"infra {iid}: bad wake_mechanism "
                f"{entry.get('wake_mechanism')!r}")
        if entry.get("quota_kind") not in (*QUOTA_KINDS, None):
            problems.append(
                f"infra {iid}: bad quota_kind {entry.get('quota_kind')!r}")
        session = entry.get("max_session_minutes")
        if session is not None and (not isinstance(session, int)
                                     or isinstance(session, bool)
                                     or session <= 0):
            problems.append(
                f"infra {iid}: bad max_session_minutes {session!r}")
        # True = clause seen, None = unchecked; False would claim a
        # clearance nobody verified.
        if entry.get("sanctions_clause") not in (True, None):
            problems.append(
                f"infra {iid}: bad sanctions_clause "
                f"{entry.get('sanctions_clause')!r}")
        # Viable means genuinely usable with no card and no KYC, so
        # both must be stated False; unknown (None) is conditional,
        # never viable (CodeSandbox shipped viable with card unstated).
        if entry.get("viable") is True and (entry.get("card") is not False
                                            or entry.get("kyc") is not False):
            problems.append(
                f"infra {iid}: viable but card/kyc not stated false")
        if not entry.get("checked_at") or not entry.get("verification"):
            problems.append(f"infra {iid}: missing checked_at/verification")
    return problems


def write_catalog(catalog: dict, affiliates: dict) -> None:
    generated_at = int(time.time())
    # Identity/probe evidence lives on providers_catalog entries; the
    # Router-read copies (provider_models, keyless) enrich from them.
    _or_entry_by_id = {}
    for _provider in catalog.get("providers_catalog", []):
        if isinstance(_provider, dict) \
                and _provider.get("provider_id") == "openrouter":
            for _m in _provider.get("models", []):
                if isinstance(_m, dict) and isinstance(_m.get("id"), str):
                    _or_entry_by_id.setdefault(_m["id"], _m)
    provider_models = []
    _pm_siblings = canonical_siblings(catalog.get("provider_models", []))
    for m in sorted(catalog.get("provider_models", []), key=lambda m: m["id"]):
        # Repair summaries persisted before a probe flipped supports_tools.
        m = refresh_openrouter_text({**m})
        original = m.get("claim_url", "")
        merged = apply_affiliate(original, affiliates)
        _identity = _identity_fields(_or_entry_by_id.get(m["id"], {}), m)
        provider_models.append({
            **m,
            "canonical_id": canonical_model_id(m["id"]),
            "is_alias": is_alias_id(m["id"]),
            "canonical_siblings": _pm_siblings.get(m["id"], []),
            "free": True,
            "price_micros": 0,
            **_identity,
            **_repair_probe_claims({**m, **_identity}),
            "role_hint": _role_hint(_or_entry_by_id.get(m["id"], {}), m),
            "latency_ms": m.get("latency_ms") if m.get("latency_ms")
            is not None else _or_entry_by_id.get(m["id"], {}).get("latency_ms"),
            # Presence is contract, not optional: a persisted entry
            # created before _entry_from_deal carried probe evidence
            # published without these keys at all while every other
            # section carried them (live audit 2026-12-21:
            # google/gemma-4-31b-it:free, 8/9 provider_models).
            "latency_measured_at": m.get("latency_measured_at")
            if m.get("latency_measured_at") is not None
            else _or_entry_by_id.get(m["id"], {}).get(
                "latency_measured_at"),
            "latency_samples": list(
                m.get("latency_samples")
                or _or_entry_by_id.get(m["id"], {}).get(
                    "latency_samples") or []),
            **_health_stamp(m),
            **_probe_stats(m),
            **quality_for(canonical_model_id(m["id"])),
            "category": m.get("category", config.CATEGORY_LLM_API),
            "claim_url": merged,
            "direct_url": m.get("direct_url", original),
            "has_affiliate": merged != original,
            "billing": _model_billing("openrouter", m.get("billing")),
            "tiers": normalize_tiers(m.get("tiers")),
            "limits": normalize_limits(m.get("limits")),
        })
    # Keyless endpoints: models as objects (Router contract), enriched
    # with probe stats from the matching providers_catalog entry. The
    # match MUST be provider-scoped: model ids repeat across providers
    # (kilo serves the same ids as openrouter, llm7 the same colon tags
    # as ollama), and an id-only first-match borrowed the other
    # provider's identity/latency — kilo's suspect flint-latest
    # published as verified, llm7's verified models as unknown
    # (2026-12-20 audit). Resolve the endpoint's own provider by
    # provider_id, then exact base_url, then a model id that exists in
    # exactly one provider; unresolved means honest unknown, never a
    # borrowed entry.
    _entry_by_provider_model = {}
    _providers_by_id = {}
    _providers_by_base_url = {}
    _entry_by_unique_model = {}
    for _provider in catalog.get("providers_catalog", []):
        if not isinstance(_provider, dict):
            continue
        _pid = _provider.get("provider_id")
        if isinstance(_pid, str):
            _providers_by_id[_pid] = _provider
            _base = (_provider.get("base_url") or "").rstrip("/")
            if _base:
                _providers_by_base_url.setdefault(_base, _pid)
        for _m in _provider.get("models", []):
            if isinstance(_m, dict) and isinstance(_m.get("id"), str):
                if isinstance(_pid, str):
                    _entry_by_provider_model[(_pid, _m["id"])] = _m
                if _m["id"] in _entry_by_unique_model:
                    _entry_by_unique_model[_m["id"]] = None
                else:
                    _entry_by_unique_model[_m["id"]] = _m
    # Sibling routes are a property of the provider's full model
    # list, not of the keyless endpoint's subset of it.
    _siblings_by_provider_model = {}
    for _pid, _provider in _providers_by_id.items():
        for _mid, _siblings in canonical_siblings(
                _provider.get("models", [])).items():
            _siblings_by_provider_model[(_pid, _mid)] = _siblings
    keyless = []
    for endpoint in catalog.get("keyless_endpoints", []):
        if not isinstance(endpoint, dict):
            continue
        endpoint_pid = endpoint.get("provider_id")
        if endpoint_pid not in _providers_by_id:
            endpoint_pid = _providers_by_base_url.get(
                (endpoint.get("base_url") or "").rstrip("/"))
        models = []
        for item in endpoint.get("models", []):
            mid = item if isinstance(item, str) else (
                item.get("id") if isinstance(item, dict) else None)
            if not isinstance(mid, str):
                continue
            if endpoint_pid:
                entry = _entry_by_provider_model.get(
                    (endpoint_pid, mid), {})
            else:
                entry = _entry_by_unique_model.get(mid) or {}
            models.append({
                "id": mid,
                "canonical_id": canonical_model_id(mid),
                "is_alias": is_alias_id(mid),
                # Provider-scoped only: unresolved endpoint gets [],
                # never another provider's sibling list.
                "canonical_siblings": _siblings_by_provider_model.get(
                    (endpoint_pid, mid), []),
                "free": True,
                "price_micros": 0,
                "supports_tools": entry.get("supports_tools"),
                "supports_vision": entry.get("supports_vision"),
                "context_length": entry.get("context_length", 0),
                "latency_ms": entry.get("latency_ms"),
                "latency_measured_at": entry.get("latency_measured_at"),
                "latency_samples": list(entry.get("latency_samples") or []),
                "role_hint": _role_hint(entry),
                # Pricing/access completeness (live audit 2026-12-20):
                # keyless copies carried no billing/limits at all, so
                # Kilo's documented anonymous rph=200 cap was invisible
                # in the section Router reads for keyless routes, while
                # the README contract promises billing/limits/tiers on
                # model entries in every section. Same provider-scoped
                # entry, normalized exactly as providers_catalog does;
                # an unresolved endpoint gets honest empty defaults,
                # never another provider's numbers.
                "category": entry.get("category",
                                      config.CATEGORY_LLM_API),
                "billing": normalize_billing(entry.get("billing")),
                "tiers": normalize_tiers(entry.get("tiers")),
                "limits": normalize_limits(entry.get("limits")),
                "added_at": entry.get("added_at", generated_at)
                if entry else None,
                **_identity_fields(entry),
                **_repair_probe_claims(entry),
                **_health_stamp(entry),
                **_probe_stats(entry),
                **quality_for(canonical_model_id(mid)),
            })
        keyless.append({**_public_keyless_endpoint(endpoint),
                        "base_url": public_base_url(
                            endpoint.get("base_url")),
                        **({"provider_id": endpoint_pid}
                           if endpoint_pid else {}),
                        # Explicit live/down + probe stamp; a down
                        # tombstone must not read as a working
                        # endpoint (Pollinations, 2026-12-22).
                        **_keyless_endpoint_health(
                            endpoint, models,
                            _providers_by_id.get(endpoint_pid)),
                        "models": models})

    # Vibe Router RemoteCatalog schema (consumed by sync_remote_catalog).
    providers = []
    if provider_models:
        providers.append({
            "id": "openrouter",
            "base_url": config.OPENROUTER_CHAT_URL,
            "models": [
                _remote_model(m["id"], m.get("context_length", 0),
                              bool(m.get("supports_tools")),
                              m.get("role_hint"),
                              m.get("supports_vision"))
                for m in provider_models
            ],
        })
    # Keyless endpoints are emitted ONLY in keyless_endpoints[] (native
    # schema). The legacy providers[] array is strictly for openrouter:
    # emitting keyless-* providers here made Router register every keyless
    # endpoint twice (legacy keyless-<slug> + native radar-<slug>).

    # Round A unified directory: ALL verified providers (OpenRouter and
    # keyless included). Additive only — the Router-facing arrays below
    # stay strictly OpenRouter-shaped.
    providers_catalog = []
    for provider in catalog.get("providers_catalog", []):
        if not isinstance(provider, dict) or not isinstance(provider.get("provider_id"), str):
            continue
        original = provider.get("claim_url", "")
        merged = apply_affiliate(original, affiliates)
        models = []
        _siblings = canonical_siblings(provider.get("models", []))
        for m in provider.get("models", []):
            if not isinstance(m, dict) or not isinstance(m.get("id"), str):
                continue
            models.append({
                "id": m["id"],
                # Derived at publish time so every entry carries it,
                # including ones loaded from an older catalog.
                "canonical_id": canonical_model_id(m["id"]),
                "is_alias": is_alias_id(m["id"]),
                "canonical_siblings": _siblings.get(m["id"], []),
                "context_length": m.get("context_length", 0),
                "supports_tools": m.get("supports_tools"),
                "supports_vision": m.get("supports_vision"),
                "upstream_listed": m.get("upstream_listed")
                if isinstance(m.get("upstream_listed"), bool) else None,
                "upstream_delisted_since": _delisted_since(
                    m, generated_at),
                "role_hint": _role_hint(m),
                "category": m.get("category", config.CATEGORY_LLM_API),
                "billing": _model_billing(provider["provider_id"],
                                          m.get("billing")),
                "tiers": normalize_tiers(m.get("tiers")),
                "limits": normalize_limits(m.get("limits")),
                **_repair_probe_claims(m),
                "identity_attempted_at": m.get("identity_attempted_at"),
                "identity_phase2_at": m.get("identity_phase2_at"),
                "identity_notes": dedupe_identity_notes(m.get("identity_notes")),
                "added_at": m.get("added_at", generated_at),
                "latency_ms": m.get("latency_ms"),
                "latency_measured_at": m.get("latency_measured_at"),
                # Raw probe window/counters round-trip through the
                # catalog; stripping them would reset stats each sweep.
                "latency_samples": list(m.get("latency_samples") or []),
                "probe_ok": _probe_counters(m)[0],
                "probe_total": _probe_counters(m)[1],
                **_health_stamp(m),
                "free": _access_section(provider) == "truly_free",
                "price_micros": 0 if _access_section(provider) == "truly_free" else None,
                **_probe_stats(m),
                **quality_for(canonical_model_id(m["id"])),
            })
        _stamp = _provider_health_stamp(provider)
        provider_out = {
            "provider_id": provider["provider_id"],
            "name": provider.get("name", provider["provider_id"]),
            "base_url": public_base_url(provider.get("base_url")),
            "trust_tier": provider.get("trust_tier", "B"),
            "access_section": _access_section(provider),
            "requires_key": bool(provider.get("requires_key", True)),
            "claim_url": merged,
            "direct_url": original,
            "has_affiliate": merged != original,
            "category": provider.get("category", config.CATEGORY_LLM_API),
            "wire_format": provider.get("wire_format", "openai_compat"),
            # Repair to the status the evidence supports (unproven
            # live_probed -> catalog_listed, quiet zero-model ->
            # stale; see _verification_status). Audit rejects the
            # unrepaired shapes.
            "verification_status": _verification_status(
                provider, models, _stamp.get("last_probe_ok_at"),
                generated_at),
            # Must round-trip: run_adapters loads previous entries from the
            # written catalog, so stripping this would re-stamp every sweep
            # and staleness could never trigger.
            "last_discovery_at": provider.get("last_discovery_at"),
            # Provider probe freshness; explicit attempt stamp wins,
            # else derived from the models (see _provider_health_stamp).
            **_stamp,
            "models": sorted(models, key=lambda m: m["id"]),
        }
        # Safe public transition toggle: when "1", the public catalog
        # keeps working for humans but stops shipping routing internals
        # (the protected router feed carries them instead).
        if config.env("PUBLIC_STRIP_ROUTER_FEED") == "1":
            provider_out.pop("base_url", None)
            provider_out.pop("wire_format", None)
        providers_catalog.append(provider_out)

    out = {
        "generated_at": generated_at,
        "provider_models": provider_models,
        "keyless_endpoints": keyless,
        "providers_catalog": providers_catalog,
        # Free-infra discovery for Vibe Agent (additive; researched
        # snapshot, verification flagged per entry).
        "infra_catalog": infra_catalog(),
        # Vibe Router RemoteCatalog compatibility
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(generated_at)),
        "providers": providers,
        "daily_free_chain": daily_free_chain(provider_models),
    }
    problems = audit_catalog(out)
    if problems:
        raise ValueError(
            "catalog audit failed, keeping last good catalog: "
            + "; ".join(problems[:20]))
    config.DOCS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = config.CATALOG_PATH.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
        fh.write("\n")
    tmp_path.replace(config.CATALOG_PATH)
    log.info("Wrote catalog: %d models, %d keyless endpoints, %d providers",
             len(provider_models), len(keyless), len(providers))


def credit_offer_deals(catalog: dict) -> list[dict]:
    """One announcement/feed deal per credits_only provider carrying a
    stated one-time grant (owner decision 2026-12-23: one-time-credit
    providers belong in Vibe Router and the announcement channels too,
    not only truly-free/daily providers). APMix hy4-flash-free was
    live in the catalog and Router offers but invisible in feed.json
    and every announcement channel, because those paths only ever saw
    extractor/OpenRouter deals.

    Provider-level, not per-model: BytePlus grants 500K tokens on each
    of 17 models and must not become 17 cards. Only models with a
    stated grant_tokens_total qualify, so unquantified credits_only
    rows (Cline IDE promos, Ollama credits) never invent a grant.
    Wording always says one-time and never implies a recurring tier.
    """
    deals = []
    for provider in catalog.get("providers_catalog", []):
        if not isinstance(provider, dict):
            continue
        if _access_section(provider) != "credits_only":
            continue
        if provider.get("verification_status") == "stale":
            continue
        granted = [
            m for m in provider.get("models", [])
            if isinstance(m, dict) and isinstance(m.get("id"), str)
            and isinstance((m.get("limits") or {}).get("grant_tokens_total"), int)
            and not isinstance((m.get("limits") or {}).get("grant_tokens_total"), bool)
            and (m.get("limits") or {}).get("grant_tokens_total") > 0
        ]
        if not granted:
            continue
        granted.sort(key=lambda m: m["id"])
        grants = sorted({m["limits"]["grant_tokens_total"] for m in granted})
        grant = grants[-1]
        # Grant scope is a stated fact, never inferred from the model
        # count: BytePlus grants 500K per model, APMix grants 5M per
        # new account shared across its models — claiming "per model"
        # for APMix doubled the offer the day a second granted model
        # appeared (live 2026-12-24). Only a scope every granted
        # model's limit_note states may be claimed; else none.
        notes = [((m.get("limits") or {}).get("limit_note") or "").lower()
                 for m in granted]
        if all("per model" in n for n in notes):
            per_model = " per model"
        elif all("per account" in n or "per new account" in n
                 for n in notes):
            per_model = " per account"
        else:
            per_model = ""
        ids = [m["id"] for m in granted]
        shown = ", ".join(ids[:5])
        if len(ids) > 5:
            shown += f" and {len(ids) - 5} more"
        status = provider.get("verification_status", "catalog_listed")
        proof = ("live-probed" if status == "live_probed"
                 else "catalog-listed, not yet live-probed")
        note = (granted[0].get("limits") or {}).get("limit_note") or ""
        summary = (
            f"One-time credit grant, not a recurring free tier: "
            f"{grant:,} grant tokens{per_model} across "
            f"{len(granted)} model(s) ({shown}), {proof}."
            + (f" {note}" if note else ""))
        claim = provider.get("claim_url", "")
        # Provider-level stated fields only when every granted model
        # states the same value: copying granted[0] published
        # BytePlus supports_tools=False (all 17 state null) and
        # context_length=1048576 (5 of 17 state 262144) on
        # 2026-12-23. Mixed or unstated publishes 0 / null.
        contexts = {m.get("context_length") for m in granted}
        only_context = contexts.pop() if len(contexts) == 1 else None
        context_length = (only_context
                          if isinstance(only_context, int)
                          and not isinstance(only_context, bool)
                          and only_context > 0 else 0)
        tools_values = {m.get("supports_tools") for m in granted}
        only_tools = tools_values.pop() if len(tools_values) == 1 else None
        supports_tools = only_tools if isinstance(only_tools, bool) else None
        vision_values = {m.get("supports_vision") for m in granted}
        only_vision = (vision_values.pop()
                       if len(vision_values) == 1 else None)
        supports_vision = (only_vision
                           if isinstance(only_vision, bool) else None)
        deals.append({
            "provider": provider["provider_id"],
            # Provider-level deal, so model_id stays empty and the
            # feed key is always "<provider>:credits": stamping the
            # sole granted model made the key flip to
            # "<provider>:credits" when a second granted model
            # appeared, and the old single-model record stayed
            # active beside its replacement (live 2026-12-24:
            # apmix:hy4-flash-free + apmix:credits, two active
            # cards for one grant). Model ids live in the summary.
            "model_id": "",
            "category": provider.get("category", config.CATEGORY_LLM_API),
            "deal_type": "credits",
            "routable": False,
            "openrouter_id": "",
            "context_length": context_length,
            "supports_tools": supports_tools,
            "supports_vision": supports_vision,
            "claim_url": claim,
            "summary": summary,
            "social_post": (
                f"One-time credits on {provider.get('name', provider['provider_id'])}: "
                f"{grant:,} grant tokens{per_model}, {len(granted)} model(s), "
                f"not a recurring free tier. {claim}"),
            "source": "catalog_credit_offer",
            # First seen = when the granted models entered the catalog.
            # This deal is re-synthesized every sweep, so stamping now
            # reset added_at each run: the portal showed both live
            # credit deals as just added forever and pinned them atop
            # the feed sort (audit 2026-12-24).
            "added_at": min(
                (m["added_at"] for m in granted
                 if isinstance(m.get("added_at"), int)
                 and not isinstance(m.get("added_at"), bool)),
                default=None),
            "billing": granted[0].get("billing"),
            "tiers": granted[0].get("tiers"),
            "limits": granted[0].get("limits"),
            "_credit_signature": (
                provider["provider_id"] + ":"
                + ",".join(f"{m['id']}={m['limits']['grant_tokens_total']}"
                           for m in granted)),
        })
    return deals


def new_credit_offer_deals(catalog: dict, state: dict) -> list[dict]:
    """Credit-offer deals not yet announced, marking them announced.

    Dedupe lives in state/seen.json (credit_offers_announced): the
    signature covers provider + granted model ids + grant sizes, so a
    repeat sweep stays silent while a genuinely new granted model or
    a changed grant announces once. Marking happens whether or not a
    channel is configured, matching verified-deal handling; channels
    stay unconfigured by owner choice and disable silently.
    """
    announced = state.get("credit_offers_announced")
    if not isinstance(announced, list):
        announced = []
    seen = {x for x in announced if isinstance(x, str)}
    fresh = []
    for deal in credit_offer_deals(catalog):
        if deal["_credit_signature"] not in seen:
            fresh.append(deal)
            seen.add(deal["_credit_signature"])
    state["credit_offers_announced"] = sorted(seen)[-200:]
    return fresh


def update_feed(new_deals: list[dict], expired_entries: list[dict],
                affiliates: dict,
                active_routable_ids: set | None = None,
                active_routable_models: dict | None = None) -> dict:
    try:
        with open(config.FEED_PATH, encoding="utf-8") as fh:
            feed = json.load(fh)
    except (OSError, ValueError):
        feed = {}
    if not isinstance(feed, dict):
        feed = {}
    raw_deals = feed.get("deals")
    deals = [d for d in raw_deals if isinstance(d, dict)] if isinstance(raw_deals, list) else []
    by_key = {d.get("key"): d for d in deals if d.get("key")}

    now = int(time.time())
    for entry in expired_entries:
        is_keyless = bool(entry.get("base_url")) and not entry.get("id")
        key = f"keyless:{entry.get('name', '')}" if is_keyless else entity_key(entry)
        existing = by_key.get(key)
        if existing:
            existing["status"] = "expired"
            existing["expired_at"] = entry.get("expired_at", now)
            existing["reason"] = entry.get("reason", "expired")
        else:
            record = {
                "key": key,
                "provider": "keyless" if is_keyless else entry.get("provider", ""),
                "model_id": entry.get("model_id", entry.get("name", "")),
                "category": entry.get("category", config.CATEGORY_LLM_API),
                "deal_type": entry.get("deal_type", "free_tier"),
                "routable": bool(entry.get("id")),
                "openrouter_id": entry.get("id", ""),
                "context_length": (
                    entry["context_length"]
                    if isinstance(entry.get("context_length"), int)
                    and not isinstance(entry.get("context_length"), bool)
                    and entry["context_length"] > 0 else 0),
                "supports_tools": (
                    entry["supports_tools"]
                    if isinstance(entry.get("supports_tools"), bool)
                    else None),
                "supports_vision": (
                    entry["supports_vision"]
                    if isinstance(entry.get("supports_vision"), bool)
                    else None),
                "claim_url": entry.get("claim_url", entry.get("base_url", "")),
                "direct_url": entry.get("direct_url", entry.get("claim_url", entry.get("base_url", ""))),
                "has_affiliate": bool(entry.get("has_affiliate", False)),
                "summary": entry.get("summary", entry.get("notes", "")),
                "social_post": entry.get("social_post", ""),
                "source": entry.get(
                    "source",
                    "openrouter" if entry.get("id") else ""),
                "status": "expired",
                "added_at": entry.get("added_at", now),
                "expired_at": entry.get("expired_at", now),
                "reason": entry.get("reason", "expired"),
                "valid_until": parse_valid_until(entry.get("valid_until")),
                "billing": _deal_billing({
                    "routable": bool(entry.get("id")),
                    "openrouter_id": entry.get("id", ""),
                    "billing": entry.get("billing")}),
                "tiers": normalize_tiers(entry.get("tiers")),
                "limits": normalize_limits(entry.get("limits")),
            }
            deals.append(record)
            by_key[key] = record

    for deal in new_deals:
        record = _deal_record(deal, affiliates)
        existing = by_key.get(record["key"])
        if existing:
            # Refreshing an active deal must never reset its age:
            # credit-offer deals are re-synthesized every sweep, so
            # update() stamped added_at=now each run and the portal
            # showed them as just added forever (audit 2026-12-24).
            # Keep the earliest first-seen time, which also heals a
            # persisted reset value when the record carries the real
            # one. A deal returning from expired is genuinely new.
            if existing.get("status") == "active":
                seen = [t for t in (existing.get("added_at"),
                                    record.get("added_at"))
                        if isinstance(t, int) and not isinstance(t, bool)
                        and t > 0]
                if seen:
                    record["added_at"] = min(seen)
            else:
                record["added_at"] = now
            existing.update(record)
            # Reactivated/refreshing deal: reason key stays, null.
            existing["reason"] = None
        else:
            deals.append(record)
            by_key[record["key"]] = record

    # Deals never expire on their own (audit 2026-12-16): an active deal
    # not refreshed for 45 days is stale news, mark it expired. But a
    # routable model carried in provider_models is never re-announced,
    # so its deal's added_at never refreshes either (audit 2026-12-22:
    # 5 active routable deals for 11 catalog models, the oldest catalog
    # models added 2026-12-01 would stale-expire mid-Jan 2027 while
    # still live in the chain, and the portal never resurrects an
    # expired feed entry from the catalog). A routable deal whose model
    # is still live therefore never stale-expires: its expiry is
    # probe-driven via expired_entries. The rule still applies to
    # non-routable promo deals and to routable deals whose model left
    # the catalog without an expired entry. A deal already
    # stale-expired while its model stayed live is repaired; a
    # probe-driven expiry is not resurrected here.
    # Stated promo end dates: backfill valid_until on records written
    # before it existed (their own summary/social text states it), then
    # expire an active deal whose stated end has passed. Live routable
    # models stay exempt (probe-driven expiry, see stale rule below).
    for deal in deals:
        if "valid_until" not in deal:
            deal["valid_until"] = stated_valid_until(
                deal.get("summary"), deal.get("social_post"))
        valid_until = parse_valid_until(deal.get("valid_until"))
        deal["valid_until"] = valid_until
        is_live_routable = bool(
            deal.get("routable") and deal.get("openrouter_id")
            and deal["openrouter_id"] in (active_routable_ids or set()))
        if (valid_until is not None and valid_until < now
                and deal.get("status") == "active"
                and not is_live_routable):
            deal["status"] = "expired"
            deal["expired_at"] = valid_until
            deal["reason"] = "promo_ended"

    live = active_routable_ids or set()
    # Credit-offer deals refreshed this sweep are live offers, however
    # old their first-seen added_at is; the 45-day rule only ages them
    # out once the grant stops being synthesized (audit 2026-12-24).
    refreshed_credit_keys = {
        entity_key(d) for d in new_deals
        if d.get("source") == "catalog_credit_offer"}
    refreshed_credit_providers = {
        (d.get("provider") or "").lower().strip() for d in new_deals
        if d.get("source") == "catalog_credit_offer"}
    for deal in deals:
        if deal.get("key") in refreshed_credit_keys:
            continue
        # A credit-offer deal is re-synthesized from the current
        # catalog every sweep, so an active one for a provider whose
        # refreshed deal carries a different key is a superseded
        # record of the same grant (live 2026-12-24:
        # apmix:hy4-flash-free stayed active beside apmix:credits
        # after a second granted model appeared). The same holds for
        # a persisted extractor deal claiming that provider's grant
        # tokens (live 2026-12-25: apmix:hy4-flash + hy4.1-flash,
        # free_tier/50M beside the one-time 5M-weighted credits
        # deal). Expire both shapes now instead of letting them
        # double-claim for 45 days.
        if (deal.get("status") == "active"
                and (deal.get("provider") or "").lower().strip()
                in refreshed_credit_providers
                and (deal.get("source") == "catalog_credit_offer"
                     or (not deal.get("routable")
                         and _claims_grant(deal)))):
            deal["status"] = "expired"
            deal["expired_at"] = now
            deal["reason"] = "superseded"
            continue
        is_live_routable = bool(
            deal.get("routable") and deal.get("openrouter_id")
            and deal["openrouter_id"] in live)
        if is_live_routable:
            if (deal.get("status") == "expired"
                    and deal.get("reason") == "stale_45d"):
                deal["status"] = "active"
                deal["expired_at"] = None
                deal["reason"] = None
            continue
        if (deal.get("status") == "active"
                and now - int(deal.get("added_at") or now) > 45 * 86400):
            deal["status"] = "expired"
            deal["expired_at"] = now
            deal["reason"] = "stale_45d"

    _repair_feed_fields(deals)
    _repair_feed_limits(deals)
    _repair_feed_billing(deals)
    _repair_feed_stated(deals, active_routable_models)
    problems = audit_feed(
        deals, active_routable_ids,
        active_models=active_routable_models,
        active_credit_deals={
            entity_key(d): d for d in new_deals
            if d.get("source") == "catalog_credit_offer"})
    if problems:
        raise ValueError(
            "feed audit failed, keeping last good feed: "
            + "; ".join(problems[:20]))

    deals.sort(key=lambda d: d.get("added_at", 0), reverse=True)
    feed = {
        "updated_at": now,
        "deals": deals[:FEED_HISTORY_LIMIT],
        "sponsored": affiliates.get("sponsored", []),
    }
    tmp_path = config.FEED_PATH.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(feed, fh, indent=2)
        fh.write("\n")
    tmp_path.replace(config.FEED_PATH)
    log.info("Wrote feed: %d deals", len(feed["deals"]))
    return feed


def _telegram_card(deal: dict) -> str:
    label = {"free_tier": "FREE TIER", "credits": "ONE-TIME CREDITS", "promo": "PROMO"}[deal["deal_type"]]
    title = deal["provider"] + (f"/{deal['model_id']}" if deal.get("model_id") else "")
    lines = [f"<b>[{label}] {html.escape(title)}</b>", html.escape(deal["summary"])]
    if deal.get("routable") and deal.get("openrouter_id"):
        meta = []
        if deal.get("context_length"):
            meta.append(f"ctx {deal['context_length']:,}")
        if isinstance(deal.get("supports_tools"), bool):
            meta.append("tools: yes" if deal["supports_tools"]
                        else "tools: no")
        if isinstance(deal.get("supports_vision"), bool):
            meta.append("vision: yes" if deal["supports_vision"]
                        else "vision: no")
        lines.append(f"<code>{html.escape(deal['openrouter_id'])}</code> ({', '.join(meta)})")
    facts = billing_highlights(deal.get("billing"), deal.get("tiers")) + limits_highlights(deal.get("limits"))
    if facts:
        lines.append(html.escape(" · ".join(facts)))
    lines.append(f'<a href="{html.escape(deal["claim_url"], quote=True)}">Claim deal</a>')
    if deal.get("has_affiliate") and deal.get("direct_url"):
        lines.append(f'<a href="{html.escape(deal["direct_url"], quote=True)}">Direct (no ref)</a>')
    return "\n".join(lines)


def _tg_send(token: str, payload: dict) -> bool:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for attempt in range(2):
        try:
            resp = requests.post(url, json=payload, timeout=config.HTTP_TIMEOUT)
        except requests.RequestException as exc:
            log.warning("Telegram send error (non-fatal): %s", exc)
            return False
        if resp.status_code == 200:
            return True
        if resp.status_code == 429 and attempt == 0:
            try:
                retry_after = int(resp.json().get("parameters", {}).get("retry_after", 5))
            except (ValueError, AttributeError):
                retry_after = 5
            log.warning("Telegram 429; retrying after %ds", retry_after)
            time.sleep(min(retry_after, 60) + 1)
            continue
        log.warning("Telegram send failed (%d): %s", resp.status_code, resp.text[:200])
        return False
    return False


def publish_telegram(deals: list[dict], affiliates: dict) -> None:
    token = config.env("TELEGRAM_BOT_TOKEN")
    chat_id = config.env("TELEGRAM_CHAT_ID")
    if not (token and chat_id):
        log.info("Telegram skipped: credentials not configured")
        return
    for i, deal in enumerate(deals):
        if i:
            time.sleep(1.1)  # stay under Telegram's ~1 msg/s per-chat flood limit
        record = _deal_record(deal, affiliates)
        _tg_send(
            token,
            {
                "chat_id": chat_id,
                "text": _telegram_card(record),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )


def _discord_embed(record: dict) -> dict:
    label = {"free_tier": "FREE TIER", "credits": "ONE-TIME CREDITS", "promo": "PROMO"}[record["deal_type"]]
    title = record["provider"] + (f"/{record['model_id']}" if record.get("model_id") else "")
    fields = []
    billing = billing_highlights(record.get("billing"), record.get("tiers"))
    if billing:
        fields.append({"name": "Billing", "value": "\n".join(f"• {b}" for b in billing)[:1024], "inline": False})
    limits = limits_highlights(record.get("limits"))
    if limits:
        fields.append({"name": "Limits", "value": " · ".join(limits)[:1024], "inline": False})
    claim = f"[Claim deal]({record['claim_url']})"
    if record.get("has_affiliate") and record.get("direct_url"):
        claim += f"\n[Direct link (no ref)]({record['direct_url']})"
    fields.append({"name": "Claim", "value": claim, "inline": False})
    return {
        "title": f"[{label}] {title}"[:256],
        "description": (record.get("summary") or "")[:2048],
        "fields": fields,
    }


def _discord_send(webhook: str, payload: dict) -> bool:
    for attempt in range(2):
        try:
            resp = requests.post(webhook, json=payload, timeout=config.HTTP_TIMEOUT)
        except requests.RequestException as exc:
            log.warning("Discord send error (non-fatal): %s", exc)
            return False
        if resp.status_code in (200, 204):
            return True
        if resp.status_code == 429 and attempt == 0:
            try:
                retry_after = float(resp.json().get("retry_after", 1))
            except (ValueError, AttributeError, TypeError):
                retry_after = 1.0
            log.warning("Discord 429; retrying after %.1fs", retry_after)
            time.sleep(min(retry_after, 60) + 0.1)
            continue
        log.warning("Discord send failed (%d): %s", resp.status_code, resp.text[:200])
        return False
    return False


def publish_discord(deals: list[dict], affiliates: dict) -> None:
    webhook = config.env("DISCORD_WEBHOOK_URL")
    if not webhook:
        log.info("Discord skipped: webhook not configured")
        return
    for i, deal in enumerate(deals):
        if i:
            time.sleep(1.1)  # stay polite with webhook rate limits
        record = _deal_record(deal, affiliates)
        _discord_send(webhook, {"embeds": [_discord_embed(record)]})


def _x_texts(deals: list[dict], affiliates: dict) -> list[str]:
    records = [_deal_record(d, affiliates) for d in deals]
    if len(records) > config.X_DIGEST_THRESHOLD:
        lines = [f"Vibe Radar: {len(records)} new free AI deals"]
        for r in records:
            name = r["provider"] + (f"/{r['model_id']}" if r.get("model_id") else "")
            lines.append(f"- {name} [{r['deal_type']}] {r['claim_url']}")
        digest = "\n".join(lines)
        if len(digest) <= X_POST_LIMIT:
            return [digest]
        # Trim to a short digest + portal link if the full list overflows.
        short = f"Vibe Radar: {len(records)} new free AI API deals just verified. Full list: https://chukarai.github.io/Vibe_Radar/"
        return [short[:X_POST_LIMIT]]
    texts = []
    for r in records:
        text = r.get("social_post") or r["summary"]
        texts.append(cap_text(text, X_POST_LIMIT))
    return texts


async def _post_x_async(texts: list[str], auth_token: str, ct0: str, proxy: str) -> None:
    from twikit import Client

    client = Client("en-US", proxy=proxy or None)
    client.set_cookies({"auth_token": auth_token, "ct0": ct0})
    for text in texts:
        await client.create_tweet(text=text)


def publish_x(deals: list[dict], affiliates: dict) -> None:
    # Publish cookies are deliberately separate from the reader cookies
    # (TWITTER_AUTH_TOKEN/TWITTER_CT0, list reading only): configuring the
    # X list source must never turn on posting from the reader account.
    auth_token = config.env("X_PUBLISH_AUTH_TOKEN")
    ct0 = config.env("X_PUBLISH_CT0")
    if not (auth_token and ct0):
        log.info("X publish skipped: credentials not configured")
        return
    if not deals:
        return
    texts = _x_texts(deals, affiliates)
    try:
        asyncio.run(_post_x_async(texts, auth_token, ct0, config.env("X_PROXY_URL")))
        log.info("X: posted %d tweet(s)", len(texts))
    except Exception as exc:  # noqa: BLE001 - X must never break the pipeline
        log.warning("X publish failed (non-fatal): %s", exc)


# ---------------------------------------------------------------------------
# Bluesky (AT Protocol). Optional + non-fatal, like every other channel.
# Posts respect the 300-grapheme limit and carry proper byte-offset link
# facets so URLs are clickable.
# ---------------------------------------------------------------------------

BLUESKY_API = "https://bsky.social/xrpc"
BLUESKY_GRAPHEME_LIMIT = 300
_URL_RE_BSKY = re.compile(r"https?://[^\s<>\"']+")


def grapheme_len(text: str) -> int:
    """Approximate grapheme-cluster count (combining marks / ZWJ glue do
    not start a new cluster). Good enough to respect the 300 limit."""
    count = 0
    for ch in text:
        if unicodedata.combining(ch) or ch in ("️", "‍"):
            continue
        count += 1
    return count


def _bluesky_facets(text: str) -> list[dict]:
    facets = []
    for match in _URL_RE_BSKY.finditer(text):
        url = match.group(0)
        byte_start = len(text[: match.start()].encode("utf-8"))
        byte_end = byte_start + len(url.encode("utf-8"))
        facets.append({
            "index": {"byteStart": byte_start, "byteEnd": byte_end},
            "features": [{"$type": "app.bsky.richtext.facet#link", "uri": url}],
        })
    return facets


def _bluesky_record(text: str) -> dict:
    text = cap_text(text, BLUESKY_GRAPHEME_LIMIT)
    record = {
        "$type": "app.bsky.feed.post",
        "text": text,
        "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
    }
    facets = _bluesky_facets(text)
    if facets:
        record["facets"] = facets
    return record


def _bluesky_session(handle: str, app_password: str):
    try:
        resp = requests.post(
            f"{BLUESKY_API}/com.atproto.server.createSession",
            json={"identifier": handle, "password": app_password},
            timeout=config.HTTP_TIMEOUT,
        )
        if resp.status_code != 200:
            log.warning("Bluesky session failed (%d)", resp.status_code)
            return None
        data = resp.json()
        return data.get("accessJwt"), data.get("did")
    except (requests.RequestException, ValueError) as exc:
        log.warning("Bluesky session error (non-fatal): %s", exc)
        return None


def _bluesky_post_text(text: str) -> bool:
    handle = config.env("BLUESKY_HANDLE")
    app_password = config.env("BLUESKY_APP_PASSWORD")
    if not (handle and app_password):
        return False
    session = _bluesky_session(handle, app_password)
    if not session:
        return False
    jwt, did = session
    try:
        resp = requests.post(
            f"{BLUESKY_API}/com.atproto.repo.createRecord",
            headers={"Authorization": f"Bearer {jwt}"},
            json={
                "repo": did,
                "collection": "app.bsky.feed.post",
                "record": _bluesky_record(text),
            },
            timeout=config.HTTP_TIMEOUT,
        )
        if resp.status_code not in (200, 201):
            log.warning("Bluesky post failed (%d): %s", resp.status_code, resp.text[:200])
            return False
        return True
    except requests.RequestException as exc:
        log.warning("Bluesky post error (non-fatal): %s", exc)
        return False


def _bluesky_texts(deals: list[dict], affiliates: dict) -> list[str]:
    records = [_deal_record(d, affiliates) for d in deals]
    if len(records) > config.X_DIGEST_THRESHOLD:
        return [
            f"Vibe Radar: {len(records)} new free AI API deals just verified. "
            "Full list: https://chukarai.github.io/Vibe_Radar/"
        ]
    texts = []
    for r in records:
        label = {"free_tier": "FREE TIER", "credits": "ONE-TIME CREDITS", "promo": "PROMO"}[r["deal_type"]]
        title = r["provider"] + (f"/{r['model_id']}" if r.get("model_id") else "")
        text = f"[{label}] {title}\n{r['summary']}\n{r['claim_url']}"
        if r.get("has_affiliate") and r.get("direct_url"):
            text += f"\nDirect (no ref): {r['direct_url']}"
        texts.append(text)
    return texts


def publish_bluesky(deals: list[dict], affiliates: dict) -> None:
    handle = config.env("BLUESKY_HANDLE")
    app_password = config.env("BLUESKY_APP_PASSWORD")
    if not (handle and app_password):
        log.info("Bluesky skipped: credentials not configured")
        return
    if not deals:
        return
    session = _bluesky_session(handle, app_password)
    if not session:
        return
    jwt, did = session
    for text in _bluesky_texts(deals, affiliates):
        try:
            resp = requests.post(
                f"{BLUESKY_API}/com.atproto.repo.createRecord",
                headers={"Authorization": f"Bearer {jwt}"},
                json={
                    "repo": did,
                    "collection": "app.bsky.feed.post",
                    "record": _bluesky_record(text),
                },
                timeout=config.HTTP_TIMEOUT,
            )
            if resp.status_code not in (200, 201):
                log.warning("Bluesky post failed (%d): %s", resp.status_code, resp.text[:200])
        except requests.RequestException as exc:
            log.warning("Bluesky post error (non-fatal): %s", exc)


# ---------------------------------------------------------------------------
# Phase 2: protected Router feed (schema_version 2). The payload is built
# in memory and pushed to the Cloudflare Worker; it is NEVER committed
# to git. The public catalog keeps working while Router migrates.
# ---------------------------------------------------------------------------

ROUTER_FEED_TIMEOUT = 15


def _router_provider_card(provider: dict, affiliates: dict) -> dict:
    original = provider.get("claim_url", "")
    merged = apply_affiliate(original, affiliates)
    models = []
    _siblings = canonical_siblings(provider.get("models", []))
    for m in provider.get("models", []):
        if not isinstance(m, dict) or not isinstance(m.get("id"), str):
            continue
        models.append({
            "id": m["id"],
            "canonical_id": canonical_model_id(m["id"]),
            "is_alias": is_alias_id(m["id"]),
            "canonical_siblings": _siblings.get(m["id"], []),
            "context_length": m.get("context_length", 0),
            "supports_tools": m.get("supports_tools"),
            "supports_vision": m.get("supports_vision"),
            "role_hint": _role_hint(m),
            "category": m.get("category", config.CATEGORY_LLM_API),
            "billing": _model_billing(provider["provider_id"],
                                      m.get("billing")),
            "tiers": normalize_tiers(m.get("tiers")),
            "limits": normalize_limits(m.get("limits")),
            **_repair_probe_claims(m),
            "added_at": m.get("added_at"),
            "upstream_listed": m.get("upstream_listed")
            if isinstance(m.get("upstream_listed"), bool) else None,
            "upstream_delisted_since": _delisted_since(m),
            "identity_attempted_at": m.get("identity_attempted_at"),
            "identity_phase2_at": m.get("identity_phase2_at"),
            "identity_notes": dedupe_identity_notes(m.get("identity_notes")),
            **_health_stamp(m),
            # Same probe evidence every catalog section carries; the
            # feed card used to drop the counters and the raw window,
            # leaving Router success_rate/latency_p50 with no way to
            # tell 1 sample from 20 (live audit 2026-12-21).
            "probe_ok": _probe_counters(m)[0],
            "probe_total": _probe_counters(m)[1],
            "latency_ms": m.get("latency_ms"),
            "latency_measured_at": m.get("latency_measured_at"),
            "latency_samples": list(m.get("latency_samples") or []),
            "free": _access_section(provider) == "truly_free",
            "price_micros": 0 if _access_section(provider) == "truly_free" else None,
            **_probe_stats(m),
            **quality_for(canonical_model_id(m["id"])),
        })
    return {
        "provider_id": provider["provider_id"],
        "name": provider.get("name", provider["provider_id"]),
        "base_url": public_base_url(provider.get("base_url")),
        "wire_format": provider.get("wire_format", "openai_compat"),
        "requires_key": bool(provider.get("requires_key", True)),
        "trust_tier": provider.get("trust_tier", "B"),
        "access_section": _access_section(provider),
        "verification_status": provider.get("verification_status", "catalog_listed"),
        **_provider_health_stamp(provider),
        "claim_url": merged,
        "direct_url": original,
        "has_affiliate": merged != original,
        "category": provider.get("category", config.CATEGORY_LLM_API),
        "models": sorted(models, key=lambda m: m["id"]),
    }


def audit_router_feed(feed: dict, catalog: dict) -> list[str]:
    """Every non-stale card/credits provider with models must reach
    Router in offers with its stated grant/billing/claim fields
    intact (owner decision 2026-12-23). A stripped grant_tokens_total
    would leave Router unable to label a one-time credit as one-time.
    """
    problems = []
    offers = {c.get("provider_id"): c
              for c in feed.get("sections", {}).get("offers", [])
              if isinstance(c, dict)}
    for provider in catalog.get("providers_catalog", []):
        if not isinstance(provider, dict):
            continue
        if _access_section(provider) not in ("card_or_deposit", "credits_only"):
            continue
        models = [m for m in provider.get("models", [])
                  if isinstance(m, dict) and isinstance(m.get("id"), str)]
        if not models or provider.get("verification_status") == "stale":
            continue
        card = offers.get(provider.get("provider_id"))
        if card is None:
            problems.append(
                f"router feed offers missing {provider.get('provider_id')}")
            continue
        if card.get("access_section") != _access_section(provider):
            problems.append(
                f"router feed {provider.get('provider_id')}: access_section "
                f"{card.get('access_section')!r} != catalog")
        if not card.get("claim_url"):
            problems.append(
                f"router feed {provider.get('provider_id')}: claim_url stripped")
        by_id = {m.get("id"): m for m in card.get("models", [])}
        for m in models:
            got = by_id.get(m["id"])
            if got is None:
                problems.append(
                    f"router feed {provider.get('provider_id')}: "
                    f"model {m['id']} missing from offers")
                continue
            want_grant = (m.get("limits") or {}).get("grant_tokens_total")
            if want_grant is not None and \
                    (got.get("limits") or {}).get("grant_tokens_total") != want_grant:
                problems.append(
                    f"router feed {provider.get('provider_id')}/{m['id']}: "
                    f"grant_tokens_total stripped")
            if got.get("free") is not False:
                problems.append(
                    f"router feed {provider.get('provider_id')}/{m['id']}: "
                    f"credits/card model must not state free=True")
    return problems


def build_router_feed(catalog: dict, affiliates: dict) -> dict:
    """Assemble the v2 router feed from the in-memory catalog."""
    generated_at = int(time.time())
    free, offers, free_unverified = [], [], []
    for provider in catalog.get("providers_catalog", []):
        if not isinstance(provider, dict) or not isinstance(provider.get("provider_id"), str):
            continue
        card = _router_provider_card(provider, affiliates)
        if not card["models"] or provider.get("verification_status") == "stale":
            # A provider with no models routes nothing (e.g. the B.AI
            # watch with no live promo yet) — leave it out of the feed.
            # Stale entries (discovery dead >7d) never leak either.
            continue
        section = _access_section(provider)
        if section == "truly_free" and provider.get("verification_status") == "live_probed":
            free.append(card)
        elif section == "truly_free":
            # Free on paper, not live-probed (no key yet): visible in
            # their own section instead of silently invisible (audit
            # finding 7, 2026-12-16). Router decides whether to route.
            free_unverified.append(card)
        elif section in ("card_or_deposit", "credits_only"):
            offers.append(card)
    log.info("Router feed sections: free=%d free_unverified=%d offers=%d",
             len(free), len(free_unverified), len(offers))
    return {
        "schema_version": 2,
        "generated_at": generated_at,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(generated_at)),
        "sections": {"free": free, "free_unverified": free_unverified,
                     "offers": offers},
        "legacy_openrouter_models": catalog.get("provider_models", []),
        # Same public shape as the catalog: internal probe-state
        # maps stay in state/seen.json, not in any feed.
        "keyless_endpoints": [
            _public_keyless_endpoint(e)
            for e in catalog.get("keyless_endpoints", [])
            if isinstance(e, dict)],
        "infra_catalog": infra_catalog(),
    }


def push_router_feed_to_worker(payload: dict) -> bool:
    """PUT the router feed to the protected Worker ingest endpoint.

    Optional + non-fatal: unset configuration logs a skip and succeeds.
    One retry on 5xx; failures never break the sweep. The ingest token
    is sent only in the Authorization header, never logged.
    """
    worker_url = config.env("RADAR_WORKER_URL").rstrip("/")
    ingest_token = config.env("RADAR_INGEST_TOKEN")
    if not worker_url or not ingest_token:
        log.info("Router feed push skipped: RADAR_WORKER_URL / RADAR_INGEST_TOKEN not configured")
        return True
    url = f"{worker_url}/v1/internal/router-feed"
    headers = {
        "Authorization": f"Bearer {ingest_token}",
        "Content-Type": "application/json",
    }
    for attempt in range(2):
        try:
            resp = requests.put(url, headers=headers, json=payload,
                                timeout=ROUTER_FEED_TIMEOUT)
        except requests.RequestException as exc:
            log.warning("Router feed push error (non-fatal): %s", exc)
            return False
        if resp.status_code in (200, 201):
            log.info("Router feed pushed to worker (%d bytes)", len(json.dumps(payload)))
            return True
        if resp.status_code >= 500 and attempt == 0:
            log.warning("Router feed push got %d; retrying once", resp.status_code)
            time.sleep(1)
            continue
        log.warning("Router feed push failed (%d): %s", resp.status_code, resp.text[:200])
        return False
    return False


def publish_baseline_summary(count: int, affiliates: dict) -> None:
    """One single summary announcement for the first populated catalog.

    Baseline models are otherwise silent (no per-model cards). This fires at
    most once, when the verified catalog first transitions from 0 to >0, and
    only on channels that are configured; it never fails the run.
    """
    text = f"Vibe Radar baseline live: {count} free models"
    token = config.env("TELEGRAM_BOT_TOKEN")
    chat_id = config.env("TELEGRAM_CHAT_ID")
    if token and chat_id:
        _tg_send(token, {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})
    webhook = config.env("DISCORD_WEBHOOK_URL")
    if webhook:
        _discord_send(webhook, {"embeds": [{"title": text}]})
    # Publish cookies only — never the reader cookies (see publish_x).
    auth_token = config.env("X_PUBLISH_AUTH_TOKEN")
    ct0 = config.env("X_PUBLISH_CT0")
    if auth_token and ct0:
        try:
            asyncio.run(_post_x_async([text], auth_token, ct0, config.env("X_PROXY_URL")))
            log.info("X: posted baseline summary")
        except Exception as exc:  # noqa: BLE001 - X must never break the pipeline
            log.warning("X baseline summary failed (non-fatal): %s", exc)
    if config.env("BLUESKY_HANDLE") and config.env("BLUESKY_APP_PASSWORD"):
        if _bluesky_post_text(text):
            log.info("Bluesky: posted baseline summary")