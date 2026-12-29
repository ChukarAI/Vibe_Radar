/* Vibe Radar portal — zero-dependency vanilla JS */
(function () {
  "use strict";

  var state = { query: "", filter: "all", quick: "all", section: "all", deals: [], providers: [], catalog: null, sponsored: [], canonicalProviders: {} };

  var els = {
    search: document.getElementById("search"),
    deals: document.getElementById("deals"),
    empty: document.getElementById("empty"),
    sponsored: document.getElementById("sponsored"),
    keylessSection: document.getElementById("keyless-section"),
    keyless: document.getElementById("keyless"),
    providersSection: document.getElementById("providers-section"),
    providers: document.getElementById("providers"),
    providersEmpty: document.getElementById("providers-empty"),
    infraSection: document.getElementById("infra-section"),
    infra: document.getElementById("infra"),
    updated: document.getElementById("status-updated"),
    counts: document.getElementById("status-counts"),
    toast: document.getElementById("toast")
  };

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  /* Context sizes are exact stated claims, never rounded (live
     audit 2026-12-29, 34 providers / 186 models): Math.round(n /
     1000) rendered 1,048,576 as "1049K CTX" on 40 models, 262,144
     as "262K" on 26, 1,000,000 as "1000K" on 15, 131,072 as "131K"
     on 10 -- 107 of the 141 stated contexts carried a label that
     was not the size the provider stated, and a 262,144 route
     badged larger than a 256,000 one by 6K instead of the real
     6,144 tokens. Compact only on an exact division (decimal
     first, so a stated 256,000 stays "256K"; binary next, so
     262,144 is also "256K" as providers name it), otherwise print
     the full number; the badge title carries the exact token
     count either way. Unstated or invalid renders nothing. */
  function fmtCtx(n) {
    if (typeof n !== "number" || !isFinite(n) || n <= 0) return null;
    if (n % 1000000 === 0) return (n / 1000000) + "M CTX";
    if (n % 1048576 === 0) return (n / 1048576) + "M CTX";
    if (n % 1000 === 0) return (n / 1000) + "K CTX";
    if (n % 1024 === 0) return (n / 1024) + "K CTX";
    return n.toLocaleString("en-US") + " CTX";
  }

  function ctxTitle(n) {
    return typeof n === "number" && isFinite(n) && n > 0
      ? n.toLocaleString("en-US") + " tokens context (stated)"
      : null;
  }

  /* Grant sizes are exact claims, never rounded: Math.round(500000 / 1e6)
     rendered BytePlus's 500K one-time grant as "1M" (2x the stated grant,
     contradicting the summary on the same card). Compact only when the
     value divides exactly; otherwise print the full number. */
  function fmtGrantTokens(n) {
    if (n % 1000000 === 0) return (n / 1000000) + "M";
    if (n >= 1000000) return (n / 1000000).toFixed(6).replace(/\.?0+$/, "") + "M";
    if (n % 1000 === 0) return (n / 1000) + "K";
    return n.toLocaleString("en-US");
  }

  function fmtAgo(ts) {
    if (!ts) return "—";
    var mins = Math.max(0, Math.floor(Date.now() / 1000 - ts) / 60);
    if (mins < 60) return Math.floor(mins) + "M AGO";
    if (mins < 1440) return Math.floor(mins / 60) + "H AGO";
    return Math.floor(mins / 1440) + "D AGO";
  }

  function safeUrl(url) {
    return typeof url === "string" && /^https:\/\//i.test(url) ? url : null;
  }

  function copyText(text) {
    function done() {
      els.toast.hidden = false;
      setTimeout(function () { els.toast.hidden = true; }, 1200);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { fallback(); });
    } else {
      fallback();
    }
    function fallback() {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); done(); } catch (e) { /* noop */ }
      document.body.removeChild(ta);
    }
  }

  /* Search covered only provider name/id + model id (deals: provider,
     ids, summary), so stated facts the portal itself badges were
     unsearchable: "vision" matched 1 of 188 live models although 55
     state supports_vision, "strong" matched 0 of 39 strong-tier
     models, "tools" 0, and a spaced query ("gemma 4") matched
     nothing because ids use dashes. Keyless and infra cards ignored
     the query entirely. Haystacks now carry only stated fields
     (capability keywords only when stated true, never guessed),
     separators normalize to spaces on both sides, and every query
     token must match. */
  function normSearch(s) {
    return String(s === undefined || s === null ? "" : s)
      .toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  }

  /* Trust-tier search (live audit 2026-12-29, 34 providers / 186
     models): "tier a", "tier b" and "tier c" each matched 186 of
     186 models -- the substring matcher read the single letter as
     "appears anywhere", and every haystack contains a, b and c
     somewhere, while the stated split is 108 tier-A models, 78
     tier-B, 0 tier-C (its one provider publishes no model). A
     single alphabetic token now matches as a whole word only; a
     single digit keeps substring matching so a spaced version
     query ("llama 3" against llama3 ids) still works. The same
     audit found the badge label words themselves unsearchable --
     "wire" 0 of 186 wire-stated models, "role vision" 0 of 12,
     "role code" 0 of 4, "identity verified" 0 of 46 (deep 0 of
     19), "limit source" 0, "same model also on" 0 of 72 -- so
     the label words join the haystacks below, stated values only.
     also_on is stamped onto provider/keyless models at load
     (like chain_position) so the provider section searches the
     same names its rows render, not only deal cards. */
  function queryMatches(hay) {
    var q = normSearch(state.query);
    if (!q) return true;
    /* Label phrases collapse to one token on both sides: AND of
       loose tokens cross-matches fields ("identity verified" hit
       suspect models on live-verified providers, 61 vs 46 live;
       "tier a" hit tier-B models whose notes contain the word
       "a", 112 vs 108). Haystacks emit the joined form beside
       the spaced words, so single-word searches still work.
       Negated phrases (live audit 2026-12-29, 186 models) were
       worse than unsearchable, they inverted: "no card" matched
       45 models of which 44 state card required or say nothing
       (1 of the 89 stated no-card), "no deposit" 44 vs 0 of 89,
       "no tools" 52 vs 0 of 29, "no vision" 46 vs 0 of 64 --
       the loose "no" substring plus the positive keyword, which
       only the true side emits. "card required" matched 45 vs
       6 stated, "free tier" all 186 vs 132, "free credits" 80
       vs 54. Negated phrases collapse to a digit-broken token
       (noc4rd, not00ls, ...) so the joined form never contains
       the positive word: a plain "tools" search stays true-only
       instead of substring-matching the no-tools token. */
    [["same model also on", "samemodelalsoon"],
     ["identity verified", "identityverified"],
     ["identity suspect", "identitysuspect"],
     ["role vision", "rolevision"], ["role code", "rolecode"],
     ["limit source", "limitsource"],
     ["tier a", "tiera"], ["tier b", "tierb"], ["tier c", "tierc"],
     ["no card", "noc4rd"], ["no deposit", "nod3posit"],
     ["no tools", "not00ls"], ["no vision", "nov1sion"],
     ["no kyc", "nokyc"], ["no phone", "nophone"],
     ["card required", "cardrequired"],
     ["deposit required", "depositrequired"],
     ["free tier", "freetier"], ["free credits", "freecredits"],
     ["non commercial", "noncommercial"],
     ["commercial ok", "commercialok"],
     /* Negation round 2 (live audit 2026-12-30, 187 models /
        19 infra): plain "checked" matched all 125 identity-
        unknown models (substring of the UNCHECKED badge token,
        0 of them identity-checked) and plain "verified" matched
        all 19 infra entries, every one RESEARCHED · UNVERIFIED.
        The negated badge words collapse to digit-broken tokens
        like the no-* phrases, so the badge word itself still
        finds exactly its side and the positive word does not
        substring-match it. "delisted" matched 0 of the 4
        NOT LISTED UPSTREAM models and "not listed" 6 (2 extra
        from notes), so that badge phrase collapses too; the
        infra section title "free infra" matched 0 of 19. */
     ["unchecked", "unch3cked"], ["unverified", "unv3rified"],
     ["not listed upstream", "notlistedupstream"],
     ["not listed", "notlisted"],
     ["free infra", "freeinfra"], ["wakes by", "wakesby"]
    ].forEach(function (pair) {
      q = q.split(pair[0]).join(pair[1]);
    });
    var h = normSearch(hay);
    var words = null;
    return q.split(" ").every(function (token) {
      if (token.length === 1 && token >= "a" && token <= "z") {
        if (!words) words = h.split(" ");
        return words.indexOf(token) !== -1;
      }
      return h.indexOf(token) !== -1;
    });
  }

  /* limits.limit_source says where the numeric caps came from
     (live 2026-12-27: docs on 126 of 187 catalog models, reported
     on 50, of which 44 carry numeric limits) yet rendered nowhere:
     a reported cap (AiHubMix 39, SambaNova 4, Atria's grant) sat
     beside docs-stated caps as an identical RPM/RPD badge, so a
     reader could not tell verified numbers from reported ones.
     The source badges only beside an actual numeric limit or
     grant -- a source over an all-null record claims no number --
     and unstated or unknown sources render nothing. */
  function limitSource(obj) {
    var l = (obj && obj.limits) || {};
    var numeric = ["rpm", "rph", "rpd", "rpw", "rpmo", "tpm", "tpd",
      "tpw", "tpmo", "concurrency", "grant_tokens_total"]
      .some(function (k) { return typeof l[k] === "number"; });
    if (!numeric) return null;
    if (l.limit_source === "docs" || l.limit_source === "reported"
        || l.limit_source === "measured") return l.limit_source;
    return null;
  }

  function limitSourceBadges(obj) {
    var source = limitSource(obj);
    if (!source) return [];
    var titles = {
      docs: "numeric limits stated in the provider docs",
      reported: "numeric limits reported, not docs-verified",
      measured: "numeric limits measured from probe response headers"
    };
    var b = el("span", "badge fact",
      "LIMIT SOURCE: " + source.toUpperCase());
    b.title = titles[source];
    return [b];
  }

  /* limits.limit_basis says what the quota is counted in (live
     2026-12-27: stated non-unknown on 177 of 189 catalog models --
     both 65, credits 56, requests 37, tokens 19) yet rendered and
     searched nowhere, and README never named the field. The numeric
     badges alone hide it exactly where it matters: 9 BazaarLink
     models badge only RPM/RPD while basis=both states a token cap
     with unpublished numbers, 5 Gemini models state basis=both with
     no numeric cap at all, and 26 credit-basis models badge an RPM
     that reads like a request quota. A stated basis badges as
     itself on model rows and deal cards; unknown, absent, or
     invalid renders nothing, never a guessed quota shape. */
  function limitBasis(obj) {
    var basis = ((obj && obj.limits) || {}).limit_basis;
    if (basis === "requests" || basis === "tokens"
        || basis === "both" || basis === "credits") return basis;
    return null;
  }

  function limitBasisBadges(obj) {
    var basis = limitBasis(obj);
    if (!basis) return [];
    var labels = {
      requests: "LIMIT BASIS: REQUESTS",
      tokens: "LIMIT BASIS: TOKENS",
      both: "LIMIT BASIS: REQUESTS + TOKENS",
      credits: "LIMIT BASIS: CREDITS"
    };
    var titles = {
      requests: "quota is counted in requests",
      tokens: "quota is counted in tokens",
      both: "quota is counted in both requests and tokens; "
        + "a missing numeric cap is unpublished, not unlimited",
      credits: "quota is counted in credits, not requests or tokens"
    };
    var b = el("span", "badge fact", labels[basis]);
    b.title = titles[basis];
    return [b];
  }

  /* Badge search coverage (live audit 2026-12-27): the portal
     badges stated facts search could not find -- "webdev" matched
     0 of 72 models carrying a webdev_rating, "p50"/"latency" 0 of
     63 measured, "probe" 0 of 65 health-stamped, "not listed
     upstream" 0 of 4 delisted fixed ids, "grant" 0 of 19 one-time
     grants, and a provider's TIER/STALE/PROBE badges were equally
     unsearchable ("stale" 0 of 1, "tier a" 0 of 14, "key required"
     0 of 31). Haystacks now carry the badge words for stated
     values only; unstated or invalid values add nothing, never a
     guessed keyword. */
  /* Badge search round 2 (live audit 2026-12-28, 34 providers /
     187 models): the first round covered the quality/probe badges,
     but the plain fact badges were still unsearchable -- "unchecked"
     matched 0 of 125 identity-unknown models (the keyword was the
     raw enum "unknown", the badge says UNCHECKED), "ctx"/"context"
     0 of 142 models with a stated context, "rpm" 0 of 113 and
     "rpd" 0 of 74 numeric caps, "reset" 0 of 112 reset windows,
     "success" 0 of 64 success rates, "rolling" 0 of 3 rolling
     aliases; on providers "live verified" matched 0 of 15
     LIVE VERIFIED cards and "quota" 0 of 5 credits_only
     (CREDITS / QUOTA badge, raw enum credits_only). Haystacks now
     carry those badge words for stated values only, mirroring the
     badge conditions exactly; unstated or invalid adds nothing.
     Negated badges (NO CARD / NO TOOLS) were left unkeyworded
     then; the 2026-12-29 negated-phrase audit below keyworded
     them as collapsed tokens instead. */
  /* Fact-line search (live audit 2026-12-29, 34 providers / 186
     models): the fact lines rendered under a model row were not in
     the haystack, so the words a reader can see could not be
     searched -- "activation" / "console" / "new users" matched 0
     of the 17 BytePlus models whose limit_note and tier condition
     state console activation for new users, "pacific" 0 of the
     reset windows stating it, "weighted" 0 of the apmix grant
     note, identity-note words 0 of 15 noted models, sibling ids
     0 of 6. The stated fact text itself now joins the haystack
     (verbatim, string values only); unstated adds nothing. The
     tier condition also renders on model rows now, not only on
     deal cards (18 catalog models carry tiers, none of them a
     provider_model, so the condition was invisible where the
     model actually lists). */
  function modelKeywords(model) {
    if (!model || typeof model !== "object") return String(model || "");
    var source = limitSource(model);
    var basis = limitBasis(model);
    var billing = model.billing || {};
    var limits = model.limits || {};
    var factText = [
      typeof limits.limit_note === "string" ? limits.limit_note : "",
      typeof limits.reset_window === "string" ? limits.reset_window : "",
      typeof model.identity_notes === "string"
        ? model.identity_notes : "",
      Array.isArray(model.canonical_siblings)
        ? model.canonical_siblings.filter(function (x) {
            return typeof x === "string";
          }).join(" ") : "",
      Array.isArray(model.also_on)
        ? model.also_on.filter(function (x) {
            return typeof x === "string";
          }).join(" ") : "",
      Array.isArray(model.tiers)
        ? model.tiers.map(function (t) {
            if (!t || typeof t !== "object") return "";
            return [typeof t.condition === "string" ? t.condition : "",
              typeof t.notes === "string" ? t.notes : ""].join(" ");
          }).join(" ") : ""
    ].join(" ");
    var limitUnits = ["rpm", "rph", "rpd", "rpw", "rpmo", "tpm",
      "tpd", "tpw", "tpmo", "concurrency"].filter(function (k) {
        return typeof limits[k] === "number";
      }).join(" ");
    return [model.id, model.canonical_id, model.role_hint, model.tier,
      model.identity,
      model.identity === "unknown" ? "unch3cked" : "",
      typeof model.context_length === "number"
        && model.context_length > 0
        ? "ctx context " + (fmtCtx(model.context_length) || "") : "",
      model.identity === "verified"
        ? (typeof model.identity_phase2_at === "number"
            && model.identity_phase2_at > 0 ? "deep" : "echo") : "",
      model.supports_vision === true ? "vision" : "",
      model.supports_tools === true ? "tools" : "",
      model.free === true ? "free" : "",
      model.is_alias === true ? "rolling alias" : "",
      typeof model.chain_position === "number"
        && model.chain_position > 0
        && Math.floor(model.chain_position) === model.chain_position
        ? "daily chain fallback" : "",
      billing.offer_type === "free_credits"
        ? "free_credits freecredits"
        : billing.offer_type === "free_tier"
          ? "free_tier freetier" : "",
      (model.tier === "strong" || model.tier === "standard"
        || model.tier === "weak")
        && typeof model.quality_score === "number"
        && model.quality_score > 0 && model.quality_score < 1
        ? "quality" : "",
      typeof model.coding_rating === "number"
        && model.coding_rating > 0 ? "coding" : "",
      typeof model.webdev_rating === "number"
        && model.webdev_rating > 0 ? "webdev" : "",
      typeof model.latency_p50_ms === "number"
        && model.latency_p50_ms > 0
        ? "latency p50" + (typeof model.samples === "number"
            && model.samples > 0 ? " samples" : "") : "",
      (typeof model.probe_total === "number" && model.probe_total > 0)
        || model.last_probe_outcome
        ? "probe " + (model.last_probe_outcome || "") : "",
      model.upstream_listed === false
        ? "delisted notlistedupstream notlisted" : "",
      typeof limits.grant_tokens_total === "number"
        ? "grant one time" : "",
      source ? "limit limits source limitsource " + source : "",
      model.identity === "verified"
        ? "identity verified identityverified"
        : model.identity === "suspect"
          ? "identity suspect identitysuspect" : "",
      model.role_hint === "code" || model.role_hint === "vision"
        ? "role " + model.role_hint + " role" + model.role_hint : "",
      Array.isArray(model.also_on) && model.also_on.some(
        function (x) { return typeof x === "string" && x.trim(); })
        ? "same model also on samemodelalsoon" : "",
      basis ? "limit basis " + (basis === "both"
        ? "both requests tokens" : basis) : "",
      limitUnits,
      typeof limits.reset_window === "string"
        && limits.reset_window.trim() ? "reset window" : "",
      typeof model.success_rate === "number"
        && model.success_rate >= 0 && model.success_rate <= 1
        && typeof model.probe_total === "number"
        && model.probe_total > 0 ? "success rate" : "",
      /* Stated-false badges search by their collapsed token only
         (see queryMatches): the spaced words would make a plain
         "tools"/"vision" search return the no-tools/no-vision
         models, and unstated states neither side. */
      billing.requires_card === true ? "card required cardrequired"
        : billing.requires_card === false ? "noc4rd" : "",
      billing.requires_deposit === false ? "nod3posit" : "",
      billing.requires_deposit === true
        || typeof billing.deposit_amount_usd === "number"
        ? "deposit required depositrequired" : "",
      model.supports_tools === false ? "not00ls" : "",
      model.supports_vision === false ? "nov1sion" : "",
      factText].join(" ");
  }

  /* wire_format is stated on every provider (live 2026-12-27: 33
     openai_compat, 1 cloudflare_workers_ai carrying 22 models) yet
     rendered and searched nowhere, so the one account-templated
     Workers AI route sat beside plain OpenAI-compatible base_urls
     with a COPY button and no sign its wire differs. The badge
     mirrors the stated value only; unstated renders nothing. */
  function wireLabel(wireFormat) {
    if (typeof wireFormat !== "string" || !wireFormat) return null;
    if (wireFormat === "openai_compat") return "OPENAI-COMPATIBLE";
    return wireFormat.replace(/_/g, " ").toUpperCase();
  }

  function wireBadge(provider) {
    var label = provider ? wireLabel(provider.wire_format) : null;
    if (!label) return null;
    var badge = el("span", "badge fact", "WIRE: " + label);
    badge.title = "wire format stated in the catalog: "
      + provider.wire_format;
    return badge;
  }

  function providerKeywords(provider) {
    if (!provider || typeof provider !== "object") return "";
    return [provider.name || "",
      provider.provider_id || "",
      provider.access_section || "",
      provider.wire_format || "",
      wireLabel(provider.wire_format)
        ? "wire " + wireLabel(provider.wire_format) : "",
      provider.trust_tier === "A" || provider.trust_tier === "B"
        || provider.trust_tier === "C"
        ? "trust tier " + provider.trust_tier
          + " tier" + provider.trust_tier.toLowerCase() : "",
      provider.verification_status || "",
      /* Mirror the providerCard badge condition exactly: only a
         live_probed provider whose last outcome is ok (or unstated
         with models published) badges LIVE VERIFIED. */
      provider.verification_status === "live_probed"
        && (provider.last_probe_outcome === "ok"
            || (!provider.last_probe_outcome
                && Array.isArray(provider.models)
                && provider.models.length > 0))
        ? "live verified" : "",
      provider.access_section === "credits_only" ? "quota" : "",
      provider.last_probe_outcome
        ? "probe " + provider.last_probe_outcome : "",
      provider.requires_key === true ? "key required"
        : provider.requires_key === false ? "keyless" : ""].join(" ");
  }

  function ownProvider(providerId) {
    var found = null;
    (state.providers || []).forEach(function (provider) {
      if (provider && provider.provider_id === providerId) found = provider;
    });
    return found;
  }

  function dealHaystack(deal) {
    return [deal.provider, deal.model_id, deal.openrouter_id,
      deal.summary, deal.deal_type, deal.status,
      deal.routable ? "routable" : "",
      modelKeywords(deal)].join(" ");
  }

  function matchesQuick(deal) {
    var b = deal.billing || {};
    switch (state.quick) {
      case "no_card": return b.requires_card === false;
      case "no_deposit": return b.requires_deposit === false;
      case "free_credits": return b.offer_type === "free_credits" || deal.deal_type === "credits";
      case "discounts": return b.offer_type === "discount" || typeof b.discount_percent === "number";
      case "tools": return deal.supports_tools === true;
      case "vision": return deal.supports_vision === true;
      case "strong": return deal.tier === "strong";
      case "code": return deal.role_hint === "code";
      default: return true;
    }
  }

  function matches(deal) {
    var status = deal.status || "active";
    switch (state.filter) {
      case "active": if (status !== "active") return false; break;
      case "free_tier": if (deal.deal_type !== "free_tier" || status !== "active") return false; break;
      case "credits": if (deal.deal_type !== "credits" || status !== "active") return false; break;
      case "routable": if (!deal.routable || status !== "active") return false; break;
      case "expired": if (status !== "expired") return false; break;
    }
    if (!matchesQuick(deal)) return false;
    return queryMatches(dealHaystack(deal));
  }

  function typeBadge(type) {
    var labels = { free_tier: "FREE TIER", credits: "CREDITS", promo: "PROMO" };
    return el("span", "badge type-" + (type || "free_tier"), labels[type] || "DEAL");
  }

  /* Compact factual badges from the rich schema. Null/unknown subfields are
     never rendered — the portal shows only what the source actually stated. */
  function factBadges(deal) {
    var out = [];
    var b = deal.billing || {};
    if (b.requires_card === false) out.push("NO CARD");
    if (b.requires_card === true) out.push("CARD REQUIRED");
    if (b.requires_deposit === false) out.push("NO DEPOSIT");
    if (typeof b.deposit_amount_usd === "number") out.push("DEPOSIT $" + b.deposit_amount_usd);
    else if (b.requires_deposit === true) out.push("DEPOSIT REQUIRED");
    if (typeof b.discount_percent === "number") out.push(b.discount_percent + "% OFF");
    if (b.promo_code) out.push("CODE: " + b.promo_code);
    /* Stated capability, both ways (live audit 2026-12-28):
       supports_tools is stated false on 31 of 189 catalog models
       and supports_vision false on 66 (81 models either way), yet
       only the true side badged -- a stated "no tools / no vision"
       route rendered exactly like the 79/67 models where the
       provider states nothing, so absence could not be read.
       Stated false now badges as itself; unstated or non-boolean
       still renders nothing, never a guessed claim. Search
       keywords mirror both sides since the 2026-12-29 negated-
       phrase audit: the false side emits only a digit-broken
       collapsed token, so a plain "tools" search stays true-only
       while "no tools" finds exactly the stated-false models. */
    if (deal.supports_tools === true) out.push("TOOLS");
    if (deal.supports_tools === false) out.push("NO TOOLS");
    if (deal.supports_vision === true) out.push("VISION");
    if (deal.supports_vision === false) out.push("NO VISION");
    var l = deal.limits || {};
    [["rpm", "RPM"], ["rph", "RPH"], ["rpd", "RPD"], ["rpw", "RPW"], ["rpmo", "RP/MO"],
     ["tpm", "TPM"], ["tpd", "TPD"], ["tpw", "TPW"], ["tpmo", "TP/MO"],
     ["concurrency", "CONC"]].forEach(function (pair) {
      if (typeof l[pair[0]] === "number") out.push(l[pair[0]] + " " + pair[1]);
    });
    if (typeof l.grant_tokens_total === "number") {
      out.push(fmtGrantTokens(l.grant_tokens_total) + " ONE-TIME GRANT TOKENS");
    }
    return out;
  }

  /* Benchmark tier + measured probe latency are headline catalog
     signals (live 2026-12-25: tier on 97 of 190 models, latency_p50
     on 65) yet rendered nowhere, while ctx/tools/vision/limits all
     show. Tier renders only when the benchmark tables actually
     cover the model (source in the title, never a guessed grade);
     P50 only when a probe measured it, with the ok/total probe
     count behind it in the title. */
  function qualityBadges(obj) {
    var out = [];
    if (obj.tier === "strong" || obj.tier === "standard"
        || obj.tier === "weak") {
      /* quality_score is stated on 95 of 189 live models
         (2026-12-27 audit, 0.322-0.637, 44 distinct values at
         3 decimals) and deal cards already join it, yet only the
         coarse tier rendered -- two strong models at 0.637 and
         0.572 badged identically while coding/webdev show their
         raw numbers. The stated score rides on the tier badge;
         absent/invalid renders the bare tier, never a guess. */
      var score = (typeof obj.quality_score === "number"
        && isFinite(obj.quality_score)
        && obj.quality_score > 0 && obj.quality_score < 1)
        ? obj.quality_score : null;
      var q = el("span", "badge quality-" + obj.tier,
        "QUALITY " + obj.tier.toUpperCase()
        + (score ? " · " + score.toFixed(3) : ""));
      var qtitle = [];
      if (obj.quality_source) qtitle.push(obj.quality_source);
      if (score) {
        qtitle.push("quality_score " + score.toFixed(4)
          + " (Elo expected score vs a 1400 anchor"
          + (String(obj.quality_source || "").indexOf("epoch:") === 0
            ? ", calibrated from Epoch ECI" : "")
          + "; compare overall-to-overall only)");
      }
      if (qtitle.length) q.title = qtitle.join(" — ");
      out.push(q);
    }
    /* Coding/WebDev ratings are separate LMArena scales stored raw
       (live 2026-12-26: coding on 87 of 191 models, webdev on 75)
       yet rendered nowhere, so a coding user saw only the overall
       tier. Each badges as itself with its source in the title;
       the scales are never blended into the tier or each other,
       and an uncovered model renders nothing. */
    if (typeof obj.coding_rating === "number" && obj.coding_rating > 0) {
      var cr = el("span", "badge fact",
        "CODING " + Math.round(obj.coding_rating));
      cr.title = (obj.coding_source || "coding rating")
        + " — compare coding-to-coding only";
      out.push(cr);
    }
    if (typeof obj.webdev_rating === "number" && obj.webdev_rating > 0) {
      var wr = el("span", "badge fact",
        "WEBDEV " + Math.round(obj.webdev_rating));
      wr.title = (obj.webdev_source || "webdev rating")
        + " — separate pool/scale";
      out.push(wr);
    }
    if (typeof obj.latency_p50_ms === "number" && obj.latency_p50_ms > 0) {
      /* Sample-count honesty (live audit 2026-12-27): p50 is
         measured on 63 models, but 8 of them rest on 1-2 latency
         samples and 35 publish samples != probe_ok (the rolling
         window, capped, is not the all-time probe counter the
         title quoted) -- a one-probe p50 badged exactly like a
         20-sample one. The badge now carries the stated window
         size; absent/invalid samples render the bare p50, never
         an invented count. */
      var n = (typeof obj.samples === "number"
        && isFinite(obj.samples) && obj.samples > 0
        && Math.floor(obj.samples) === obj.samples)
        ? obj.samples : null;
      var l = el("span", "badge fact",
        "P50 " + Math.round(obj.latency_p50_ms) + "MS"
        + (n ? " · " + n + (n === 1 ? " SAMPLE" : " SAMPLES") : ""));
      var title = [];
      if (n) title.push("p50 over " + n + " latency sample"
        + (n === 1 ? "" : "s"));
      if (typeof obj.probe_ok === "number"
          && typeof obj.probe_total === "number" && obj.probe_total > 0) {
        title.push("probe " + obj.probe_ok + "/" + obj.probe_total + " ok");
      }
      if (title.length) l.title = title.join("; ");
      out.push(l);
    }
    return out;
  }

  /* role_hint is stated on every catalog model (live 2026-12-26:
     175 chat / 12 vision / 4 code of 191) yet rendered nowhere and
     no quick filter could find the code models -- CODING rating
     covers only 1 of the 4. Non-chat roles badge as themselves
     (chat is the default and stays silent); ROLE: VISION is the
     model's primary role, distinct from the VISION capability
     badge, and covers vision-role routes whose supports_vision
     is unstated. Unknown/absent role renders nothing. */
  function roleBadges(obj) {
    if (obj.role_hint === "code" || obj.role_hint === "vision") {
      var r = el("span", "badge fact",
        "ROLE: " + obj.role_hint.toUpperCase());
      r.title = "primary role derived from the model id";
      return [r];
    }
    return [];
  }

  /* is_alias marks a rolling ~vendor/model-latest route (live
     2026-12-26: 3 of 191 catalog models, 1 of 10 provider_models,
     1 of 11 keyless) that resolves to whatever build is newest
     upstream, not a pinned model, and carries no benchmark tier.
     It rendered exactly like a concrete model, so a reader could
     pin a route whose underlying model changes under them.
     Only a stated true badges; false/absent stays silent. */
  /* daily_free_chain is the ordered fallback walk Router tries
     (live 2026-12-28: 8 of the 9 provider_models, quality-ranked),
     yet the portal rendered and searched it nowhere: the deal
     board sorts by added_at and provider rows by identity, so a
     reader could not tell which models are in the chain or in
     what order they would be tried. Position badges only from
     the catalog's own chain list; a model outside it, and an
     expired deal (historical), render nothing. */
  function chainPositions(catalog) {
    var map = {};
    var chain = catalog && Array.isArray(catalog.daily_free_chain)
      ? catalog.daily_free_chain : [];
    chain.forEach(function (entry, idx) {
      if (typeof entry !== "string") return;
      var slash = entry.indexOf("/");
      if (slash <= 0 || slash === entry.length - 1) return;
      var key = entry.slice(0, slash) + "|" + entry.slice(slash + 1);
      if (map[key] === undefined) map[key] = idx + 1;
    });
    return map;
  }

  function chainBadges(obj) {
    var pos = obj && obj.chain_position;
    if (typeof pos !== "number" || pos <= 0
        || Math.floor(pos) !== pos) return [];
    var b = el("span", "badge fact", "DAILY CHAIN #" + pos);
    b.title = "position " + pos + " in daily_free_chain, the "
      + "ordered free fallback walk";
    return [b];
  }

  function aliasBadges(obj) {
    if (obj.is_alias === true) {
      var a = el("span", "badge fact", "ROLLING ALIAS");
      a.title = "rolling alias: resolves to the newest upstream build, "
        + "not a pinned model";
      return [a];
    }
    return [];
  }

  /* Probe reliability is measured on 66 of 190 live models
     (2026-12-25 audit: 26 below 100%, 7 below 50%, 1 at 0%) yet
     rendered nowhere -- a model answering 1 of 3 probes looked
     exactly like one answering 12 of 12, and the 4 models whose
     last probe failed (transient/auth) showed no trace of it.
     The badge renders only with the ok/total counters behind the
     rate (title), never from a bare rate; a failed last probe
     badges as itself. Unprobed models render nothing. */
  function reliabilityBadges(obj) {
    var out = [];
    if (typeof obj.success_rate === "number"
        && obj.success_rate >= 0 && obj.success_rate <= 1
        && typeof obj.probe_ok === "number"
        && typeof obj.probe_total === "number"
        && obj.probe_total > 0) {
      var cls = obj.success_rate >= 0.9 ? "identity-verified"
        : obj.success_rate < 0.5 ? "identity-suspect" : "fact";
      var r = el("span", "badge " + cls,
        "PROBE " + Math.round(obj.success_rate * 100) + "% OK");
      r.title = "probe " + obj.probe_ok + "/" + obj.probe_total + " ok";
      out.push(r);
    }
    if (obj.last_probe_outcome && obj.last_probe_outcome !== "ok") {
      out.push(el("span", "badge identity-suspect",
        "LAST PROBE: " + String(obj.last_probe_outcome)
          .replace(/_/g, " ").toUpperCase()));
    }
    return out;
  }

  /* Freshness is stated but rendered nowhere (2026-12-26 audit:
     last_verified on 66 of 191 catalog models, ages 0h to 108h with
     11 over 24h; last_discovery_at on all 34 providers, tokenrouter
     236h old and stale, atria 66h). A model last probed ok 4 days
     ago rendered exactly like one verified this sweep, and a stale
     provider card gave no age for its STALE badge. The model badge
     shows the last successful probe age (exact date in the title,
     suspect class past the 7-day stale horizon); provider and
     keyless cards carry a freshness fact line. Unstated or
     non-numeric timestamps render nothing, never a guessed age. */
  function freshnessBadges(obj) {
    var ts = obj && obj.last_verified;
    if (typeof ts !== "number" || !(ts > 0)) return [];
    var stale = Date.now() / 1000 - ts > 7 * 86400;
    var b = el("span", "badge " + (stale ? "identity-suspect" : "fact"),
      "VERIFIED " + fmtAgo(ts));
    b.title = "last successful probe "
      + new Date(ts * 1000).toISOString().slice(0, 10);
    return [b];
  }

  function providerFreshnessLines(provider) {
    var parts = [];
    if (provider && typeof provider.last_discovery_at === "number"
        && provider.last_discovery_at > 0) {
      parts.push("Catalog checked " + fmtAgo(provider.last_discovery_at));
    }
    if (provider && typeof provider.last_probe_ok_at === "number"
        && provider.last_probe_ok_at > 0) {
      parts.push("last ok probe " + fmtAgo(provider.last_probe_ok_at));
    }
    return parts.length ? [parts.join(" \u00b7 ")] : [];
  }

  function keylessFreshnessLines(endpoint) {
    var parts = [];
    if (endpoint && typeof endpoint.last_verified === "number"
        && endpoint.last_verified > 0) {
      parts.push("Verified " + fmtAgo(endpoint.last_verified));
    }
    if (endpoint && typeof endpoint.last_probe_at === "number"
        && endpoint.last_probe_at > 0
        && endpoint.last_probe_outcome
        && endpoint.last_probe_outcome !== "ok") {
      parts.push("last probe " + fmtAgo(endpoint.last_probe_at)
        + " (" + String(endpoint.last_probe_outcome)
          .replace(/_/g, " ") + ")");
    }
    return parts.length ? [parts.join(" \u00b7 ")] : [];
  }

  function appendFreshnessLines(parent, lines) {
    if (!lines.length) return;
    var box = el("div", "deal-facts");
    lines.forEach(function (line) {
      box.appendChild(el("div", "fact-line", "\u25b8 " + line));
    });
    parent.appendChild(box);
  }

  /* limit_note / reset_window are stated on 33 / 115 of 191 live
     models (2026-12-26 audit) yet rendered nowhere: the numeric
     limit badges alone hid that a grant is one-time with console
     activation required, that a cap is per-IP anonymous with the
     signed-in number unpublished, or when a daily quota resets.
     Both render verbatim as fact lines, only when stated as a
     non-empty string; unstated renders nothing. */
  function limitLines(obj) {
    var l = (obj && obj.limits) || {};
    var out = [];
    if (typeof l.reset_window === "string" && l.reset_window.trim()) {
      out.push("Reset window: " + l.reset_window.trim());
    }
    if (typeof l.limit_note === "string" && l.limit_note.trim()) {
      out.push("Limit note: " + l.limit_note.trim());
    }
    return out;
  }

  function appendLimitLines(parent, obj) {
    var lines = limitLines(obj);
    if (!lines.length) return;
    var box = el("div", "deal-facts");
    lines.forEach(function (line) {
      box.appendChild(el("div", "fact-line", "▸ " + line));
    });
    parent.appendChild(box);
  }

  /* identity_notes states why a model is suspect (live audit
     2026-12-28: notes on 16 of 188 catalog models, every one of
     them identity=suspect, 5 of them also on the keyless Kilo
     card) yet the only rendering was the SUSPECT badge title --
     hover text a phone reader never sees, so the badge warned
     without ever saying whether the route echoed the wrong model
     name, failed the canary, or failed the context needle. The
     note renders verbatim as a fact line on model rows and deal
     cards, only when stated as a non-empty string; absent or
     unstated renders nothing. */
  function identityNoteLines(obj) {
    var note = obj && obj.identity_notes;
    if (typeof note !== "string" || !note.trim()) return [];
    return ["Identity note: " + note.trim()];
  }

  function appendIdentityNoteLines(parent, obj) {
    var lines = identityNoteLines(obj);
    if (!lines.length) return;
    var box = el("div", "deal-facts");
    lines.forEach(function (line) {
      box.appendChild(el("div", "fact-line", "▸ " + line));
    });
    parent.appendChild(box);
  }

  /* canonical_siblings names the other same-provider routes to the
     same canonical model (live 2026-12-26: 6 of 191 catalog models,
     3 BazaarLink pairs -- bare zero-priced id + vendor :free route).
     Both routes are real and stay published, but they rendered as
     unrelated models, so a reader could not tell the pair is one
     model (possibly different quota pools). The sibling ids render
     verbatim as a fact line, only when stated as non-empty strings;
     empty/absent renders nothing. */
  function siblingLines(obj) {
    var sibs = obj && obj.canonical_siblings;
    if (!Array.isArray(sibs)) return [];
    var ids = sibs.filter(function (x) {
      return typeof x === "string" && x.trim();
    }).map(function (x) { return x.trim(); });
    if (!ids.length) return [];
    return ["Same model also listed as: " + ids.join(", ")];
  }

  function appendSiblingLines(parent, obj) {
    var lines = siblingLines(obj);
    if (!lines.length) return;
    var box = el("div", "deal-facts");
    lines.forEach(function (line) {
      box.appendChild(el("div", "fact-line", "\u25b8 " + line));
    });
    parent.appendChild(box);
  }

  /* canonical_id groups the same model across providers (live
     2026-12-26: 25 canonical models on 2+ providers, 77 of 191
     catalog models; nemotron-3-nano-omni alone on 6). A reader who
     found the model under one provider had no way to see the other
     free routes to it, which is the fallback that matters when one
     quota runs out. The other provider names render as a fact line;
     a model on one provider only renders nothing.
     Live audit 2026-12-29: the bare names presented gated routes as
     equal fallbacks -- 72 models carry the line, 52 of them name a
     non-truly_free route, 18 name only gated catalog_listed routes,
     and AiHubMix (card_or_deposit, catalog_listed, never probed)
     headed all 8 OpenRouter deal cards. Each name now carries its
     stated access/probe qualifier unless it is a truly_free
     live-probed route, and those proven free routes sort first. */
  function canonicalProviders(catalog) {
    var map = {};
    var providers = catalog && Array.isArray(catalog.providers_catalog)
      ? catalog.providers_catalog : [];
    providers.forEach(function (p) {
      if (!p || typeof p.provider_id !== "string") return;
      var models = Array.isArray(p.models) ? p.models : [];
      models.forEach(function (m) {
        if (!m || typeof m.canonical_id !== "string"
            || !m.canonical_id) return;
        var list = map[m.canonical_id] || (map[m.canonical_id] = []);
        var seen = list.some(function (x) { return x.id === p.provider_id; });
        if (!seen) {
          list.push({ id: p.provider_id,
            name: (typeof p.name === "string" && p.name) || p.provider_id,
            access_section: p.access_section,
            verification_status: p.verification_status });
        }
      });
    });
    return map;
  }

  function alsoOnNames(map, canonicalId, ownProviderId) {
    if (!map || typeof canonicalId !== "string") return [];
    var list = map[canonicalId];
    if (!Array.isArray(list)) return [];
    function rank(x) {
      if (x.access_section === "truly_free"
          && x.verification_status === "live_probed") return 0;
      if (x.access_section === "truly_free") return 1;
      if (x.access_section === "credits_only") return 2;
      if (x.access_section === "card_or_deposit") return 3;
      return 4;
    }
    return list.filter(function (x) {
      return x && x.id !== ownProviderId
        && typeof x.name === "string" && x.name.trim();
    }).slice().sort(function (a, b) { return rank(a) - rank(b); })
      .map(function (x) {
        var parts = [];
        if (x.access_section === "card_or_deposit") {
          parts.push("card/deposit");
        } else if (x.access_section === "credits_only") {
          parts.push("credits/quota");
        }
        if (x.verification_status === "catalog_listed") {
          parts.push("catalog-listed, not live-probed");
        } else if (x.verification_status === "stale") {
          parts.push("stale");
        }
        var name = x.name.trim();
        return parts.length ? name + " (" + parts.join(", ") + ")" : name;
      });
  }

  function alsoOnLines(obj) {
    var names = obj && obj.also_on;
    if (!Array.isArray(names)) return [];
    var clean = names.filter(function (x) {
      return typeof x === "string" && x.trim();
    }).map(function (x) { return x.trim(); });
    if (!clean.length) return [];
    return ["Same model also on: " + clean.join(", ")];
  }

  function appendAlsoOnLines(parent, obj) {
    var lines = alsoOnLines(obj);
    if (!lines.length) return;
    var box = el("div", "deal-facts");
    lines.forEach(function (line) {
      box.appendChild(el("div", "fact-line", "\u25b8 " + line));
    });
    parent.appendChild(box);
  }

  function tierLines(deal) {
    if (!Array.isArray(deal.tiers)) return [];
    return deal.tiers.filter(function (t) { return t && t.condition; }).map(function (t) {
      var bits = [t.condition];
      if (typeof t.credits_usd === "number") bits.push("$" + t.credits_usd);
      if (typeof t.rpd === "number") bits.push(t.rpd + " RPD");
      if (typeof t.rpm === "number") bits.push(t.rpm + " RPM");
      if (t.notes) bits.push(t.notes);
      return bits.join(" · ");
    });
  }

  function appendTierLines(parent, obj) {
    var lines = tierLines(obj);
    if (!lines.length) return;
    var box = el("div", "deal-facts");
    lines.forEach(function (line) {
      box.appendChild(el("div", "fact-line", "▸ " + line));
    });
    parent.appendChild(box);
  }

  function dealCard(deal) {
    var expired = deal.status === "expired";
    var card = el("article", "card" + (expired ? " expired" : ""));

    var head = el("div", "card-head");
    var title = deal.provider || "unknown";
    if (deal.model_id) title += "/" + deal.model_id;
    head.appendChild(el("div", "card-title", title));
    var badges = el("div", "badges");
    badges.appendChild(typeBadge(deal.deal_type));
    badges.appendChild(el("span", "badge status-" + (expired ? "expired" : "active"),
      expired ? "EXPIRED" : "ACTIVE"));
    if (deal.routable) badges.appendChild(el("span", "badge", "ROUTABLE"));
    head.appendChild(badges);
    card.appendChild(head);

    if (deal.summary) card.appendChild(el("p", "card-summary", deal.summary));

    var facts = factBadges(deal);
    var quality = chainBadges(deal)
      .concat(deal.identity ? [identityBadge(deal)] : [])
      .concat(aliasBadges(deal)).concat(roleBadges(deal))
      .concat(qualityBadges(deal))
      .concat(reliabilityBadges(deal))
      .concat(limitBasisBadges(deal))
      .concat(limitSourceBadges(deal))
      .concat(freshnessBadges(deal));
    if (facts.length || quality.length) {
      var factRow = el("div", "badges fact-badges");
      facts.forEach(function (f) { factRow.appendChild(el("span", "badge fact", f)); });
      quality.forEach(function (b) { factRow.appendChild(b); });
      card.appendChild(factRow);
    }
    appendTierLines(card, deal);
    appendLimitLines(card, deal);
    appendIdentityNoteLines(card, deal);
    appendSiblingLines(card, deal);
    appendAlsoOnLines(card, deal);

    var meta = el("div", "card-meta");
    var ctx = fmtCtx(deal.context_length);
    if (ctx) {
      var ctxSpan = el("span", null, ctx);
      ctxSpan.title = ctxTitle(deal.context_length);
      meta.appendChild(ctxSpan);
    }
    if (meta.childNodes.length) card.appendChild(meta);

    var copyId = deal.openrouter_id || deal.model_id;
    if (copyId) {
      var row = el("div", "model-id-row");
      row.appendChild(el("code", null, copyId));
      var btn = el("button", "copy-btn", "COPY");
      btn.type = "button";
      btn.addEventListener("click", function () { copyText(copyId); });
      row.appendChild(btn);
      card.appendChild(row);
    }

    var actions = el("div", "card-actions");
    var url = safeUrl(deal.claim_url);
    if (url && !expired) {
      var link = el("a", "claim-link", "CLAIM ↗");
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      actions.appendChild(link);
      // Transparent affiliate UX: the clean link sits right beside Claim,
      // only when an affiliate ref was actually added.
      var direct = deal.has_affiliate ? safeUrl(deal.direct_url) : null;
      if (direct) {
        var dlink = el("a", "direct-link", "direct (no ref)");
        dlink.href = direct;
        dlink.target = "_blank";
        dlink.rel = "noopener noreferrer";
        actions.appendChild(dlink);
      }
    }
    card.appendChild(actions);

    var foot = expired
      ? "EXPIRED " + fmtAgo(deal.expired_at) + (deal.reason ? " // " + String(deal.reason).toUpperCase() : "")
      : "ADDED " + fmtAgo(deal.added_at)
        + (deal.valid_until
          ? " // UNTIL " + new Date(deal.valid_until * 1000).toISOString().slice(0, 10)
          : "");
    card.appendChild(el("div", "card-foot", foot));
    return card;
  }

  function sponsoredCard(slot) {
    var card = el("article", "card sponsored");
    var head = el("div", "card-head");
    head.appendChild(el("div", "card-title", slot.title || "Sponsored"));
    var badges = el("div", "badges");
    badges.appendChild(el("span", "badge sponsored-tag", "SPONSORED"));
    head.appendChild(badges);
    card.appendChild(head);
    if (slot.description) card.appendChild(el("p", "card-summary", slot.description));
    var url = safeUrl(slot.url);
    if (url) {
      var actions = el("div", "card-actions");
      var link = el("a", "claim-link", "VISIT ↗");
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer sponsored";
      actions.appendChild(link);
      card.appendChild(actions);
    }
    return card;
  }

  function keylessCard(endpoint, visibleModels) {
    /* A down tombstone (0 working models, latest probe dead) must not
       render like a live endpoint: status is explicit in the catalog,
       models.length is the fallback for older catalogs. */
    var down = endpoint.status === "down"
      || (endpoint.status !== "live"
          && !(Array.isArray(endpoint.models) && endpoint.models.length));
    var card = el("article", "card keyless-card" + (down ? " expired" : ""));
    var head = el("div", "card-head");
    head.appendChild(el("div", "card-title", endpoint.name || "Endpoint"));
    var badges = el("div", "badges");
    badges.appendChild(el("span", "badge " + (down ? "status-expired" : "status-live"),
      down ? "KEYLESS · DOWN" : "KEYLESS · LIVE"));
    /* Identity verdicts are per model (live 2026-12-25: Kilo 6 of 7
       keyless models suspect, 1 verified); a bare name list under a
       KEYLESS · LIVE badge hid that entirely. The header carries the
       suspect count and every model row its own identity badge. */
    var models = (Array.isArray(visibleModels) ? visibleModels
      : (Array.isArray(endpoint.models) ? endpoint.models : []))
      .map(function (m) { return typeof m === "string" ? { id: m } : m; })
      .filter(function (m) { return m && m.id; });
    var suspect = models.filter(function (m) {
      return m.identity === "suspect";
    }).length;
    if (suspect) {
      badges.appendChild(el("span", "badge identity-suspect",
        suspect + "/" + models.length + " IDENTITY SUSPECT"));
    }
    /* The endpoint's wire is its own provider's stated wire_format,
       never borrowed from another provider serving the same model. */
    var wire = wireBadge(ownProvider(endpoint.provider_id));
    if (wire) badges.appendChild(wire);
    head.appendChild(badges);
    card.appendChild(head);
    if (down) {
      card.appendChild(el("p", "card-summary",
        "No working models right now; re-probed every sweep, recovery is automatic."));
    } else if (endpoint.notes) {
      card.appendChild(el("p", "card-summary", endpoint.notes));
    }
    var row = el("div", "model-id-row");
    row.appendChild(el("code", null, endpoint.base_url || ""));
    var btn = el("button", "copy-btn", "COPY");
    btn.type = "button";
    btn.addEventListener("click", function () { copyText(endpoint.base_url || ""); });
    row.appendChild(btn);
    card.appendChild(row);
    appendFreshnessLines(card, keylessFreshnessLines(endpoint));
    models.forEach(function (m) {
      card.appendChild(modelRow(m, endpoint.provider_id));
    });
    return card;
  }

  /* ---- Providers directory (providers_catalog[]): trust-first --------
     Sort order is strict: Trust Tier (A -> B -> C), then Identity
     (verified -> unknown -> suspect), then Freshness (newest first). */
  var TIER_RANK = { A: 0, B: 1, C: 2 };
  var IDENTITY_RANK = { verified: 0, unknown: 1, suspect: 2 };
  var SECTION_LABELS = {
    truly_free: "TRULY FREE",
    card_or_deposit: "CARD OR DEPOSIT",
    credits_only: "CREDITS / QUOTA"
  };

  function identityRank(model) {
    var r = IDENTITY_RANK[model.identity || "unknown"];
    return r === undefined ? 1 : r;
  }

  /* Deal board order (live audit 2026-12-28): buildDeals appends
     the never-announced catalog models (6 of the 12 active deals
     that day) after the whole feed, so under ALL the board ran
     active, expired, active... with 6 live routable deals below
     every expired card, the oldest a November tombstone. Active
     deals now sort first, newest added first; expired deals
     follow, most recently expired first. Missing or invalid
     timestamps sort as oldest within their group, never guessed. */
  function sortDeals(deals) {
    function stamp(deal) {
      var ts = deal.status === "expired"
        ? (deal.expired_at || deal.added_at) : deal.added_at;
      return (typeof ts === "number" && isFinite(ts) && ts > 0)
        ? ts : 0;
    }
    return deals.slice().sort(function (a, b) {
      var d = (a.status === "expired" ? 1 : 0)
        - (b.status === "expired" ? 1 : 0);
      if (d) return d;
      return stamp(b) - stamp(a);
    });
  }

  function sortModels(models) {
    return models.slice().sort(function (a, b) {
      var d = identityRank(a) - identityRank(b);
      if (d) return d;
      return (b.added_at || 0) - (a.added_at || 0);
    });
  }

  function sortProviders(providers) {
    return providers.slice().sort(function (a, b) {
      var d = (TIER_RANK[a.trust_tier] !== undefined ? TIER_RANK[a.trust_tier] : 1)
            - (TIER_RANK[b.trust_tier] !== undefined ? TIER_RANK[b.trust_tier] : 1);
      if (d) return d;
      /* Zero-model providers stay in the directory (ALL PROVIDERS) but
         never above a same-tier provider with models to actually use. */
      var emptyA = a.models && a.models.length ? 0 : 1;
      var emptyB = b.models && b.models.length ? 0 : 1;
      if (emptyA !== emptyB) return emptyA - emptyB;
      var bestA = Math.min.apply(null, a.models.map(identityRank).concat([1]));
      var bestB = Math.min.apply(null, b.models.map(identityRank).concat([1]));
      if (bestA !== bestB) return bestA - bestB;
      var freshA = Math.max.apply(null, a.models.map(function (m) { return m.added_at || 0; }).concat([0]));
      var freshB = Math.max.apply(null, b.models.map(function (m) { return m.added_at || 0; }).concat([0]));
      return freshB - freshA;
    });
  }

  function modelMatchesQuick(model) {
    var b = model.billing || {};
    switch (state.quick) {
      case "no_card": return b.requires_card === false;
      case "no_deposit": return b.requires_deposit === false;
      case "free_credits": return b.offer_type === "free_credits";
      case "discounts": return b.offer_type === "discount" || typeof b.discount_percent === "number";
      case "tools": return model.supports_tools === true;
      case "vision": return model.supports_vision === true;
      case "strong": return model.tier === "strong";
      case "code": return model.role_hint === "code";
      default: return true;
    }
  }

  /* Quick filters narrowed deals and provider models but not the
     keyless/infra sections (live audit 2026-12-28): keyless models
     carry the same billing/tools/vision/tier/role fields, yet all
     11 rendered under every quick filter -- TOOLS showed the 8
     stated-no-tools models, STRONG the 10 non-strong, and
     FREE CREDITS / DISCOUNTS / CODE all 11 although none match --
     and a search matching one keyless model showed its whole
     endpoint, unlike provider cards. Keyless rows now filter like
     provider rows (quick + endpoint-or-model search match); a
     zero-model/down endpoint shows only under "all", mirroring
     zero-model providers. Infra entries state card but no
     deposit/tools/vision/tier/role/offer field, so only NO CARD
     can match them (stated card === false); every other quick
     filter hides them rather than guessing a field they do not
     carry. */
  function keylessVisibleModels(models, endpointHay) {
    return (Array.isArray(models) ? models : []).filter(function (m) {
      if (!m || typeof m !== "object" || !m.id) return false;
      if (!modelMatchesQuick(m)) return false;
      return queryMatches(endpointHay + " " + modelKeywords(m));
    });
  }

  function infraMatchesQuick(entry) {
    if (state.quick === "all") return true;
    if (state.quick === "no_card") {
      return !!entry && entry.card === false;
    }
    return false;
  }

  /* Identity depth is stated but rendered nowhere (2026-12-26
     audit: 47 of 191 catalog models identity verified, but only
     17 carry identity_phase2_at -- a conclusive Phase 2
     canary/needle check; the other 30 are verified on the Phase 1
     echo alone, which a substituting gateway can fake by echoing
     the requested name, and all 10 provider_models are echo-only.
     Deal cards rendered no identity at all. The badge now states
     the depth it actually proved; suspect carries its Phase 2
     date beside the notes. Unstated phase2 never upgrades. */
  function identityBadge(model) {
    var phase2 = typeof model.identity_phase2_at === "number"
      && model.identity_phase2_at > 0
      ? new Date(model.identity_phase2_at * 1000)
          .toISOString().slice(0, 10)
      : null;
    if (model.identity === "verified") {
      var badge = el("span", "badge identity-verified",
        phase2 ? "IDENTITY VERIFIED \u00b7 DEEP"
               : "IDENTITY VERIFIED \u00b7 ECHO");
      badge.title = phase2
        ? "Phase 2 canary/needle identity check passed " + phase2
        : "model name echoed back on probe; no conclusive Phase 2 "
          + "canary check recorded (a substituting gateway can echo "
          + "the requested name)";
      return badge;
    }
    if (model.identity === "suspect") {
      var suspect = el("span", "badge identity-suspect", "SUSPECT");
      var parts = [];
      if (model.identity_notes) parts.push(model.identity_notes);
      if (phase2) parts.push("Phase 2 check " + phase2);
      if (parts.length) suspect.title = parts.join(" \u00b7 ");
      return suspect;
    }
    return el("span", "badge identity-unknown", "UNCHECKED");
  }

  function modelRow(model, providerId) {
    var row = el("div", "model-row");
    var idCell = el("div", "model-id-row");
    idCell.appendChild(el("code", null, model.id));
    var btn = el("button", "copy-btn", "COPY");
    btn.type = "button";
    btn.addEventListener("click", function () { copyText(model.id); });
    idCell.appendChild(btn);
    row.appendChild(idCell);
    var badges = el("div", "badges");
    badges.appendChild(identityBadge(model));
    /* A fixed-set model the provider no longer lists upstream must
       not render like a listed one (typhoon v2.1 / SEA-LION Llama,
       2026-12-24 audit); the since date is the delisting age. */
    if (model.upstream_listed === false) {
      var delisted = el("span", "badge identity-suspect",
        "NOT LISTED UPSTREAM");
      if (model.upstream_delisted_since) {
        delisted.title = "Not listed upstream since "
          + new Date(model.upstream_delisted_since * 1000)
            .toISOString().slice(0, 10);
      }
      badges.appendChild(delisted);
    }
    chainBadges(model).forEach(function (b) { badges.appendChild(b); });
    aliasBadges(model).forEach(function (b) { badges.appendChild(b); });
    roleBadges(model).forEach(function (b) { badges.appendChild(b); });
    qualityBadges(model).forEach(function (b) { badges.appendChild(b); });
    reliabilityBadges(model).forEach(function (b) { badges.appendChild(b); });
    limitBasisBadges(model).forEach(function (b) { badges.appendChild(b); });
    limitSourceBadges(model).forEach(function (b) { badges.appendChild(b); });
    freshnessBadges(model).forEach(function (b) { badges.appendChild(b); });
    var ctx = fmtCtx(model.context_length);
    if (ctx) {
      var ctxBadge = el("span", "badge fact", ctx);
      ctxBadge.title = ctxTitle(model.context_length);
      badges.appendChild(ctxBadge);
    }
    factBadges(model).forEach(function (f) { badges.appendChild(el("span", "badge fact", f)); });
    row.appendChild(badges);
    appendTierLines(row, model);
    appendLimitLines(row, model);
    appendIdentityNoteLines(row, model);
    appendSiblingLines(row, model);
    appendAlsoOnLines(row, { also_on: alsoOnNames(
      state.canonicalProviders, model.canonical_id, providerId) });
    return row;
  }

  function providerCard(provider, models) {
    var card = el("article", "card provider-card");
    var head = el("div", "card-head");
    head.appendChild(el("div", "card-title", provider.name || provider.provider_id));
    var badges = el("div", "badges");
    /* Trust is a stated verdict (A/B/C), never a default: an
       unstated or invalid tier badges nothing instead of the
       invented "TIER B" this used to render. */
    if (provider.trust_tier === "A" || provider.trust_tier === "B"
        || provider.trust_tier === "C") {
      badges.appendChild(el("span",
        "badge tier-" + provider.trust_tier.toLowerCase(),
        "TIER " + provider.trust_tier));
    }
    /* Verification badge states only what the last probe proved: a
       live_probed provider whose latest outcome is auth/dead/gated is
       not "live verified", a live_probed provider with no published
       models and no probe outcome has verified nothing either, and
       catalog_listed says nothing about card/deposit (the
       access-section badge carries that). A failure outcome badges
       as itself whatever the status: an unproven provider is now
       catalog_listed (no ok probe ever), and its auth/gated/not-free
       stamp is still the reason the card is empty. Stale is its own
       badge, never CATALOG LISTED. */
    var hasModels = Array.isArray(provider.models) && provider.models.length > 0;
    if (provider.verification_status === "stale") {
      badges.appendChild(el("span", "badge status-catalog", "STALE"));
    } else if (provider.verification_status === "live_probed"
        && (provider.last_probe_outcome === "ok"
            || (!provider.last_probe_outcome && hasModels))) {
      badges.appendChild(el("span", "badge status-live", "LIVE VERIFIED"));
    } else if (provider.last_probe_outcome
        && provider.last_probe_outcome !== "ok") {
      badges.appendChild(el("span", "badge status-catalog",
        "PROBE: " + String(provider.last_probe_outcome).replace(/_/g, " ").toUpperCase()));
    } else if (provider.verification_status === "live_probed") {
      badges.appendChild(el("span", "badge status-catalog", "NO MODELS RIGHT NOW"));
    } else {
      badges.appendChild(el("span", "badge status-catalog", "CATALOG LISTED"));
    }
    if (SECTION_LABELS[provider.access_section]) {
      badges.appendChild(el("span", "badge fact", SECTION_LABELS[provider.access_section]));
    }
    if (provider.requires_key === true || provider.requires_key === false) {
      badges.appendChild(el("span", "badge fact",
        provider.requires_key ? "KEY REQUIRED" : "KEYLESS"));
    }
    var wire = wireBadge(provider);
    if (wire) badges.appendChild(wire);
    head.appendChild(badges);
    card.appendChild(head);

    var baseRow = el("div", "model-id-row");
    baseRow.appendChild(el("code", null, provider.base_url || ""));
    var baseBtn = el("button", "copy-btn", "COPY");
    baseBtn.type = "button";
    baseBtn.addEventListener("click", function () { copyText(provider.base_url || ""); });
    baseRow.appendChild(baseBtn);
    card.appendChild(baseRow);
    appendFreshnessLines(card, providerFreshnessLines(provider));

    if (!hasModels) {
      /* Say why the card is empty instead of hiding the provider: the
         reason is whatever the last probe/catalog check actually
         proved, and recovery is automatic on a later sweep. */
      var emptyNotes = {
        account_gated: "No models published right now: free models are gated on this account. Re-probed every sweep; publishing resumes automatically once the gate lifts.",
        auth: "No models published right now: the latest probe was rejected (auth). Re-probed every sweep; publishing resumes automatically once access works.",
        dead: "No models published right now: the latest probe found the endpoint down. Re-probed every sweep; recovery is automatic.",
        transient: "No models published right now: the latest probe failed transiently. Re-probed every sweep; recovery is automatic.",
        not_free: "No models published right now: the latest probe found no free route. Re-checked every sweep."
      };
      card.appendChild(el("p", "card-summary",
        provider.verification_status === "stale"
          ? "No models published right now: no successful catalog check or probe for over 7 days. Re-checked every sweep; publishing resumes automatically on recovery."
          : emptyNotes[provider.last_probe_outcome]
            || (provider.verification_status === "catalog_listed"
              ? "No free models listed right now; the catalog is re-checked every sweep."
              : "No free models discovered right now; re-checked every sweep.")));
    }

    sortModels(models).forEach(function (m) {
      card.appendChild(modelRow(m, provider.provider_id));
    });

    var actions = el("div", "card-actions");
    var url = safeUrl(provider.claim_url);
    if (url) {
      var link = el("a", "claim-link", "GET ACCESS ↗");
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      actions.appendChild(link);
      var direct = provider.has_affiliate ? safeUrl(provider.direct_url) : null;
      if (direct) {
        var dlink = el("a", "direct-link", "direct (no ref)");
        dlink.href = direct;
        dlink.target = "_blank";
        dlink.rel = "noopener noreferrer";
        actions.appendChild(dlink);
      }
    }
    card.appendChild(actions);
    return card;
  }

  /* The empty banner keyed only on the deal board (live audit
     2026-12-28): searching a provider with no feed deal --
     ollama (30 models), aihubmix (38), cloudflare (22), kilo
     (7, also keyless), gemini (5), groq (4) -- showed
     "NO SIGNALS MATCH. ADJUST SEARCH OR FILTERS." directly
     above the matching provider/keyless cards. The banner now
     shows only when deals, providers, keyless, and infra all
     came up empty; sponsored slots are not a search match and
     never suppress it. */
  function nothingMatches(deals, providers, staticShown) {
    return !(deals > 0) && !(providers > 0) && !(staticShown > 0);
  }

  function renderProviders() {
    if (!els.providersSection) return 0;
    els.providers.textContent = "";
    var shown = 0;
    sortProviders(state.providers).forEach(function (provider) {
      if (state.section !== "all" && provider.access_section !== state.section) return;
      if (!provider.models || !provider.models.length) {
        /* Zero-model providers belong in ALL PROVIDERS with their
           empty reason, but a model-level quick filter (tools, no
           card, ...) has no model to match, so they only show under
           "all" and when the search names the provider. */
        if (state.quick !== "all") return;
        if (!queryMatches(providerKeywords(provider))) return;
        els.providers.appendChild(providerCard(provider, []));
        shown++;
        return;
      }
      var models = (provider.models || []).filter(function (m) {
        if (!modelMatchesQuick(m)) return false;
        return queryMatches(providerKeywords(provider) + " "
          + modelKeywords(m));
      });
      if (!models.length) return;
      els.providers.appendChild(providerCard(provider, models));
      shown++;
    });
    els.providersSection.hidden = state.providers.length === 0;
    els.providersEmpty.hidden = shown > 0;
    return shown;
  }

  function render() {
    els.deals.textContent = "";
    var visible = sortDeals(state.deals.filter(matches));
    visible.forEach(function (deal) { els.deals.appendChild(dealCard(deal)); });
    var providersShown = renderProviders();
    var staticShown = renderStatic();
    els.empty.hidden = !nothingMatches(
      visible.length, providersShown, staticShown);
    var active = state.deals.filter(function (d) { return (d.status || "active") === "active"; }).length;
    var expired = state.deals.length - active;
    els.counts.textContent = active + " ACTIVE // " + expired + " EXPIRED";
  }

  function renderStatic() {
    els.sponsored.textContent = "";
    if (state.sponsored.length) {
      state.sponsored.forEach(function (slot) { els.sponsored.appendChild(sponsoredCard(slot)); });
      els.sponsored.hidden = false;
    }
    var rawKeyless = state.catalog && state.catalog.keyless_endpoints;
    var keyless = Array.isArray(rawKeyless)
      ? rawKeyless.filter(function (ep) { return ep && typeof ep === "object"; })
      : [];
    els.keyless.textContent = "";
    var keylessShown = 0;
    keyless.slice().sort(function (a, b) {
      var da = a.status === "down" ? 1 : 0;
      var db = b.status === "down" ? 1 : 0;
      return da - db;
    }).forEach(function (ep) {
      var endpointHay = [ep.provider_id, ep.name, ep.status, "keyless",
        typeof ep.notes === "string" ? ep.notes : "",
        providerKeywords(ownProvider(ep.provider_id))].join(" ");
      var allModels = (Array.isArray(ep.models) ? ep.models : [])
        .map(function (m) { return typeof m === "string" ? { id: m } : m; })
        .filter(function (m) { return m && m.id; });
      if (!allModels.length) {
        /* Down/zero-model tombstone: no model for a quick filter
           to match, so it shows only under "all" when the search
           names the endpoint, like zero-model providers. */
        if (state.quick !== "all") return;
        if (!queryMatches(endpointHay)) return;
        els.keyless.appendChild(keylessCard(ep, []));
        keylessShown++;
        return;
      }
      var visible = keylessVisibleModels(allModels, endpointHay);
      if (!visible.length) return;
      els.keyless.appendChild(keylessCard(ep, visible));
      keylessShown++;
    });
    els.keylessSection.hidden = keylessShown === 0;
    var rawInfra = state.catalog && state.catalog.infra_catalog;
    var infra = Array.isArray(rawInfra)
      ? rawInfra.filter(function (e) { return e && typeof e === "object"; })
          .slice().sort(function (a, b) { return (a.rank || 999) - (b.rank || 999); })
      : [];
    els.infra.textContent = "";
    var infraShown = 0;
    infra.forEach(function (e) {
      var hay = infraKeywords(e);
      if (!infraMatchesQuick(e)) return;
      if (!queryMatches(hay)) return;
      els.infra.appendChild(infraCard(e));
      infraShown++;
    });
    els.infraSection.hidden = infraShown === 0;
    return keylessShown + infraShown;
  }

  /* Infra haystack, stated values only. Negated badges carry the
     collapsed token queryMatches maps the phrase to (2026-12-29
     audit) beside the spaced words, so plain "kyc"/"phone" --
     which have no stated-true side in the infra catalog -- still
     find the NO KYC / NO PHONE entries. */
  function infraKeywords(e) {
    return [e.name, e.id, e.category,
        /* Digit-broken like the badge token (2026-12-30 audit):
           raw "researched_unverified" made plain "verified"
           match all 19 unverified entries. A future verified
           value keeps the plain word and stays findable. */
        typeof e.verification === "string"
          ? e.verification.replace(/unverified/gi, "unv3rified") : "",
        "free infra freeinfra",
        e.viable === true ? "viable" : "conditional",
        e.card === false ? "no card noc4rd" : "",
        e.kyc === false ? "no kyc nokyc" : "",
        e.phone === false ? "no phone nophone" : "",
        e.commercial === true ? "commercial ok commercialok"
          : e.commercial === false
            ? "non commercial noncommercial" : "",
        e.sanctions_clause === true
          ? "country eligibility clause check your own country" : "",
        e.wake_mechanism, e.quota_kind, e.monthly_limit,
        /* Rendered runtime lines are searchable text (2026-12-30
           audit): "wakes by" matched 0 of the 9 cards rendering
           it, "recurring allowance" 0 of 17, "max session" 1 of
           2, and the CHECKED date line 1 of 19 ("checked" via a
           notes word) with the date itself 0 of 19. Mirror the
           infraCard conditions exactly; unstated adds nothing. */
        typeof e.wake_mechanism === "string" && e.wake_mechanism
          ? "wakesby " + e.wake_mechanism.replace(/_/g, " ") : "",
        e.quota_kind === "one_time" ? "one-time credit not monthly"
          : e.quota_kind === "recurring" ? "recurring allowance" : "",
        typeof e.max_session_minutes === "number"
          && e.max_session_minutes > 0
          ? "max session " + e.max_session_minutes + " min" : "",
        typeof e.checked_at === "string" && e.checked_at
          ? "checked " + e.checked_at : "",
        /* Rendered fact text is searchable text (2026-12-29 audit):
           sleep/wake lines and the spec line rendered on 15/2/11
           of 19 infra cards but were absent from the haystack. */
        typeof e.sleep === "string" ? "sleep " + e.sleep : "",
        typeof e.wake === "string" ? "wake " + e.wake : "",
        typeof e.vcpu === "number" ? e.vcpu + " vcpu" : "",
        typeof e.ram_mb === "number"
          ? (e.ram_mb >= 1024 ? (e.ram_mb / 1024) + " gb ram"
            : e.ram_mb + " mb ram") : "",
        typeof e.storage_gb === "number"
          ? e.storage_gb + " gb storage" : "",
        e.notes].join(" ");
  }

  function infraCard(entry) {
    var card = el("article", "card provider-card");
    var head = el("div", "card-head");
    head.appendChild(el("div", "card-title", entry.name || entry.id));
    var badges = el("div", "badges");
    badges.appendChild(el("span", "badge fact", "#" + (entry.rank || "?") + " " + String(entry.category || "host").toUpperCase()));
    badges.appendChild(el("span", "badge status-catalog", "RESEARCHED · UNVERIFIED"));
    /* The viable verdict is the point of the catalog: viable=true is
       researched usable with no card/KYC, viable=null is conditional
       (unconfirmed card rule, eligibility clause, cannot run
       services...). Rendering both identically hid that 7 of 19
       entries are conditional, Altare at rank 2 included. */
    badges.appendChild(el("span", "badge " + (entry.viable === true ? "status-live" : "identity-suspect"),
      entry.viable === true ? "VIABLE" : "CONDITIONAL"));
    if (entry.card === false) badges.appendChild(el("span", "badge fact", "NO CARD"));
    if (entry.kyc === false) badges.appendChild(el("span", "badge fact", "NO KYC"));
    if (entry.phone === false) badges.appendChild(el("span", "badge fact", "NO PHONE"));
    if (entry.commercial === true) badges.appendChild(el("span", "badge fact", "COMMERCIAL OK"));
    if (entry.commercial === false) badges.appendChild(el("span", "badge fact", "NON-COMMERCIAL"));
    head.appendChild(badges);
    card.appendChild(head);
    var specs = [];
    if (entry.vcpu) specs.push(entry.vcpu + " vCPU");
    if (entry.ram_mb) specs.push(entry.ram_mb >= 1024 ? (entry.ram_mb / 1024) + " GB RAM" : entry.ram_mb + " MB RAM");
    if (entry.storage_gb) specs.push(entry.storage_gb + " GB storage");
    if (entry.monthly_limit) specs.push(entry.monthly_limit);
    if (specs.length) card.appendChild(el("p", "card-summary", specs.join(" · ")));
    if (entry.sleep) card.appendChild(el("p", "card-summary", "Sleep: " + entry.sleep));
    if (entry.wake) card.appendChild(el("p", "card-summary", "Wake: " + entry.wake));
    var runtime = [];
    if (entry.wake_mechanism) runtime.push("wakes by " + entry.wake_mechanism.replace(/_/g, " "));
    if (entry.quota_kind === "one_time") runtime.push("one-time credit, not monthly");
    if (entry.quota_kind === "recurring") runtime.push("recurring allowance");
    if (entry.max_session_minutes) runtime.push("max session " + entry.max_session_minutes + " min");
    if (runtime.length) card.appendChild(el("p", "card-summary", runtime.join(" · ")));
    if (entry.sanctions_clause === true) {
      card.appendChild(el("p", "card-summary",
        "Country-eligibility clause in its terms: check your own country."));
    }
    /* The research caveats live in notes (17 of 19 entries): ToS scope
       may kill agent workloads, outbound allowlist only, cannot run
       services. A card that hides them oversells the entry. */
    if (entry.notes) card.appendChild(el("p", "card-summary", entry.notes));
    var actions = el("div", "card-actions");
    var url = safeUrl(entry.claim_url);
    if (url) {
      var link = el("a", "claim-link", "GET ACCESS ↗");
      link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer";
      actions.appendChild(link);
    }
    if (entry.checked_at) actions.appendChild(el("span", "card-meta", "CHECKED " + entry.checked_at));
    card.appendChild(actions);
    return card;
  }

  function buildDeals(feed, catalog) {
    var rawCatalogModels = catalog && catalog.provider_models;
    var catalogModels = Array.isArray(rawCatalogModels)
      ? rawCatalogModels.filter(function (m) { return m && typeof m === "object" && typeof m.id === "string"; })
      : [];
    var byId = {};
    catalogModels.forEach(function (m) { byId[m.id] = m; });
    /* Cross-provider routes to the same canonical model, for the
       "Same model also on" line. provider_models is OpenRouter-only,
       so a deal joined to a catalog model excludes openrouter; a
       non-OpenRouter feed deal resolves its canonical model through
       its own provider entry. Expired deals stay historical. */
    var canonMap = canonicalProviders(catalog);
    var chainPos = chainPositions(catalog);
    var canonByRoute = {};
    var identityByRoute = {};
    var rawProviders = catalog && Array.isArray(catalog.providers_catalog)
      ? catalog.providers_catalog : [];
    rawProviders.forEach(function (p) {
      if (!p || typeof p.provider_id !== "string") return;
      (Array.isArray(p.models) ? p.models : []).forEach(function (m) {
        if (m && typeof m.id === "string"
            && typeof m.canonical_id === "string") {
          canonByRoute[p.provider_id + "|" + m.id] = m.canonical_id;
        }
        if (m && typeof m.id === "string"
            && typeof m.identity === "string" && m.identity) {
          identityByRoute[p.provider_id + "|" + m.id] = m;
        }
      });
    });

    var rawDeals = feed && feed.deals;
    var deals = Array.isArray(rawDeals)
      ? rawDeals.filter(function (d) { return d && typeof d === "object"; }).slice()
      : [];
    var inFeed = {};
    deals.forEach(function (d) {
      if (d.openrouter_id) inFeed[d.openrouter_id] = true;
      if (d.key) inFeed[d.key] = true;
    });
    // Catalog models never announced (e.g. first-run baseline) still belong on
    // the board; models already in the feed keep their feed status (expired
    // entries must not be resurrected by the catalog).
    catalogModels.forEach(function (m) {
      var key = (m.provider || "") + ":" + (m.model_id || "");
      if (inFeed[m.id] || inFeed[key]) return;
      deals.push({
        provider: m.provider, model_id: m.model_id, deal_type: m.deal_type || "free_tier",
        routable: true, openrouter_id: m.id, context_length: m.context_length,
        supports_tools: m.supports_tools, supports_vision: m.supports_vision,
        role_hint: m.role_hint, is_alias: m.is_alias,
        chain_position: chainPos["openrouter|" + m.id] || null,
        identity: m.identity,
        identity_phase2_at: m.identity_phase2_at,
        identity_notes: m.identity_notes,
        canonical_siblings: m.canonical_siblings,
        also_on: alsoOnNames(canonMap, m.canonical_id, "openrouter"),
        tier: m.tier, quality_score: m.quality_score,
        quality_source: m.quality_source,
        coding_rating: m.coding_rating, coding_source: m.coding_source,
        webdev_rating: m.webdev_rating, webdev_source: m.webdev_source,
        latency_p50_ms: m.latency_p50_ms, samples: m.samples,
        success_rate: m.success_rate,
        last_verified: m.last_verified,
        last_probe_outcome: m.last_probe_outcome,
        probe_ok: m.probe_ok, probe_total: m.probe_total,
        claim_url: m.claim_url, summary: m.summary,
        direct_url: m.direct_url, has_affiliate: m.has_affiliate,
        billing: m.billing, tiers: m.tiers, limits: m.limits,
        status: "active", added_at: m.added_at
      });
    });
    return deals.map(function (d) {
      var m = d.openrouter_id && byId[d.openrouter_id];
      if (m && (d.status || "active") === "active") {
        d.context_length = d.context_length || m.context_length;
        if (d.supports_tools === undefined) d.supports_tools = m.supports_tools;
        /* Vision stated on the live catalog model fills an unstated
           feed value; a stated false is a real claim and stays. */
        if ((d.supports_vision === undefined || d.supports_vision === null)
            && typeof m.supports_vision === "boolean") {
          d.supports_vision = m.supports_vision;
        }
        /* Tier/latency live only in the catalog (feed deals carry
           neither); the catalog copy is also the fresher one, so an
           active deal always shows the live values, null included. */
        d.role_hint = m.role_hint || null;
        d.is_alias = m.is_alias === true;
        d.chain_position = chainPos["openrouter|" + m.id] || null;
        /* Identity lives only in the catalog (feed deals carry
           none); the live verdict + depth always win. */
        d.identity = m.identity || null;
        d.identity_phase2_at = (typeof m.identity_phase2_at
          === "number") ? m.identity_phase2_at : null;
        d.identity_notes = m.identity_notes || null;
        d.canonical_siblings = Array.isArray(m.canonical_siblings)
          ? m.canonical_siblings : [];
        d.also_on = alsoOnNames(canonMap, m.canonical_id, "openrouter");
        d.tier = m.tier || null;
        d.quality_score = (typeof m.quality_score === "number")
          ? m.quality_score : null;
        d.quality_source = m.quality_source || null;
        d.coding_rating = (typeof m.coding_rating === "number")
          ? m.coding_rating : null;
        d.coding_source = m.coding_source || null;
        d.webdev_rating = (typeof m.webdev_rating === "number")
          ? m.webdev_rating : null;
        d.webdev_source = m.webdev_source || null;
        d.latency_p50_ms = (typeof m.latency_p50_ms === "number")
          ? m.latency_p50_ms : null;
        d.samples = (typeof m.samples === "number") ? m.samples : null;
        d.success_rate = (typeof m.success_rate === "number")
          ? m.success_rate : null;
        d.last_verified = (typeof m.last_verified === "number")
          ? m.last_verified : null;
        d.last_probe_outcome = m.last_probe_outcome || null;
        d.probe_ok = m.probe_ok;
        d.probe_total = m.probe_total;
        if (d.billing === undefined) d.billing = m.billing;
        if (d.tiers === undefined) d.tiers = m.tiers;
        if (d.limits === undefined) d.limits = m.limits;
        if (d.direct_url === undefined) d.direct_url = m.direct_url;
        if (d.has_affiliate === undefined) d.has_affiliate = m.has_affiliate;
      } else if ((d.status || "active") === "active"
          && typeof d.provider === "string"
          && typeof d.model_id === "string" && d.model_id) {
        d.also_on = alsoOnNames(canonMap,
          canonByRoute[d.provider + "|" + d.model_id], d.provider);
        d.chain_position = chainPos[d.provider + "|" + d.model_id] || null;
        var own = identityByRoute[d.provider + "|" + d.model_id];
        if (own) {
          d.identity = own.identity;
          d.identity_phase2_at = (typeof own.identity_phase2_at
            === "number") ? own.identity_phase2_at : null;
          d.identity_notes = own.identity_notes || null;
        }
      } else {
        d.chain_position = null;
      }
      return d;
    });
  }

  function loadJson(path) {
    return fetch(path, { cache: "no-store" }).then(function (r) {
      return r.ok ? r.json() : null;
    }).catch(function () { return null; });
  }

  function init() {
    els.search.addEventListener("input", function () {
      state.query = els.search.value.trim().toLowerCase();
      render();
    });
    Array.prototype.forEach.call(document.querySelectorAll(".chip[data-filter]"), function (chip) {
      chip.addEventListener("click", function () {
        document.querySelectorAll(".chip[data-filter]").forEach(function (c) { c.classList.remove("active"); });
        chip.classList.add("active");
        state.filter = chip.getAttribute("data-filter");
        render();
      });
    });
    Array.prototype.forEach.call(document.querySelectorAll(".chip[data-quick]"), function (chip) {
      chip.addEventListener("click", function () {
        document.querySelectorAll(".chip[data-quick]").forEach(function (c) { c.classList.remove("active"); });
        chip.classList.add("active");
        state.quick = chip.getAttribute("data-quick");
        render();
      });
    });
    Array.prototype.forEach.call(document.querySelectorAll(".chip[data-section]"), function (chip) {
      chip.addEventListener("click", function () {
        document.querySelectorAll(".chip[data-section]").forEach(function (c) { c.classList.remove("active"); });
        chip.classList.add("active");
        state.section = chip.getAttribute("data-section");
        render();
      });
    });

    Promise.all([loadJson("feed.json"), loadJson("catalog.json")]).then(function (results) {
      var feed = results[0], catalog = results[1];
      state.catalog = catalog;
      state.sponsored = feed && Array.isArray(feed.sponsored)
        ? feed.sponsored.filter(function (slot) { return slot && typeof slot === "object"; })
        : [];
      state.canonicalProviders = canonicalProviders(catalog);
      var chainPos = chainPositions(catalog);
      (catalog && Array.isArray(catalog.providers_catalog)
        ? catalog.providers_catalog : []).forEach(function (p) {
        (p && Array.isArray(p.models) ? p.models : []).forEach(
          function (m) {
            if (m && typeof m === "object") {
              m.chain_position = chainPos[p.provider_id + "|" + m.id]
                || null;
              m.also_on = alsoOnNames(state.canonicalProviders,
                m.canonical_id, p.provider_id);
            }
          });
      });
      (catalog && Array.isArray(catalog.keyless_endpoints)
        ? catalog.keyless_endpoints : []).forEach(function (ep) {
        (ep && Array.isArray(ep.models) ? ep.models : []).forEach(
          function (m) {
            if (m && typeof m === "object") {
              m.chain_position = chainPos[ep.provider_id + "|" + m.id]
                || null;
              m.also_on = alsoOnNames(state.canonicalProviders,
                m.canonical_id, ep.provider_id);
            }
          });
      });
      state.deals = buildDeals(feed, catalog);
      var rawProviders = catalog && catalog.providers_catalog;
      state.providers = Array.isArray(rawProviders)
        ? rawProviders.filter(function (p) {
            /* Keep zero-model providers: the section is ALL PROVIDERS,
               and a gated/auth/dead provider hidden entirely gives
               the reader no way to learn why it publishes nothing. */
            return p && typeof p === "object" && Array.isArray(p.models);
          })
        : [];
      var ts = (feed && feed.updated_at) || (catalog && catalog.generated_at);
      els.updated.textContent = ts ? "LAST SWEEP: " + fmtAgo(ts) : "AWAITING FIRST SWEEP";
      renderStatic();
      render();
    });
  }

  init();
})();