/* Vibe Radar portal — zero-dependency vanilla JS */
(function () {
  "use strict";

  var state = { query: "", filter: "all", quick: "all", deals: [], catalog: null, sponsored: [] };

  var els = {
    search: document.getElementById("search"),
    deals: document.getElementById("deals"),
    empty: document.getElementById("empty"),
    sponsored: document.getElementById("sponsored"),
    keylessSection: document.getElementById("keyless-section"),
    keyless: document.getElementById("keyless"),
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

  function fmtCtx(n) {
    if (!n) return null;
    return n >= 1000 ? Math.round(n / 1000) + "K CTX" : n + " CTX";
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

  function matchesQuick(deal) {
    var b = deal.billing || {};
    switch (state.quick) {
      case "no_card": return b.requires_card === false;
      case "no_deposit": return b.requires_deposit === false;
      case "free_credits": return b.offer_type === "free_credits" || deal.deal_type === "credits";
      case "discounts": return b.offer_type === "discount" || typeof b.discount_percent === "number";
      case "tools": return deal.supports_tools === true;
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
    if (!state.query) return true;
    var hay = [deal.provider, deal.model_id, deal.openrouter_id, deal.summary, deal.deal_type]
      .join(" ").toLowerCase();
    return hay.indexOf(state.query) !== -1;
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
    var l = deal.limits || {};
    [["rpm", "RPM"], ["rpd", "RPD"], ["rpw", "RPW"], ["rpmo", "RP/MO"],
     ["tpm", "TPM"], ["tpd", "TPD"], ["concurrency", "CONC"]].forEach(function (pair) {
      if (typeof l[pair[0]] === "number") out.push(l[pair[0]] + " " + pair[1]);
    });
    return out;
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
    if (facts.length) {
      var factRow = el("div", "badges fact-badges");
      facts.forEach(function (f) { factRow.appendChild(el("span", "badge fact", f)); });
      card.appendChild(factRow);
    }
    var tiers = tierLines(deal);
    if (tiers.length) {
      var tierBox = el("div", "deal-facts");
      tiers.forEach(function (t) { tierBox.appendChild(el("div", "fact-line", "▸ " + t)); });
      card.appendChild(tierBox);
    }

    var meta = el("div", "card-meta");
    var ctx = fmtCtx(deal.context_length);
    if (ctx) meta.appendChild(el("span", null, ctx));
    if (deal.routable) {
      meta.appendChild(el("span", deal.supports_tools ? "yes" : "no",
        "TOOLS: " + (deal.supports_tools ? "YES" : "NO")));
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
      : "ADDED " + fmtAgo(deal.added_at);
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

  function keylessCard(endpoint) {
    var card = el("article", "card");
    var head = el("div", "card-head");
    head.appendChild(el("div", "card-title", endpoint.name || "Endpoint"));
    var badges = el("div", "badges");
    badges.appendChild(el("span", "badge", "KEYLESS"));
    head.appendChild(badges);
    card.appendChild(head);
    if (endpoint.notes) card.appendChild(el("p", "card-summary", endpoint.notes));
    var row = el("div", "model-id-row");
    row.appendChild(el("code", null, endpoint.base_url || ""));
    var btn = el("button", "copy-btn", "COPY");
    btn.type = "button";
    btn.addEventListener("click", function () { copyText(endpoint.base_url || ""); });
    row.appendChild(btn);
    card.appendChild(row);
    if (Array.isArray(endpoint.models) && endpoint.models.length) {
      card.appendChild(el("div", "card-meta", "MODELS: " + endpoint.models.join(", ")));
    }
    return card;
  }

  function render() {
    els.deals.textContent = "";
    var visible = state.deals.filter(matches);
    visible.forEach(function (deal) { els.deals.appendChild(dealCard(deal)); });
    els.empty.hidden = visible.length > 0;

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
    if (keyless.length) {
      keyless.forEach(function (ep) { els.keyless.appendChild(keylessCard(ep)); });
      els.keylessSection.hidden = false;
    }
  }

  function buildDeals(feed, catalog) {
    var rawCatalogModels = catalog && catalog.provider_models;
    var catalogModels = Array.isArray(rawCatalogModels)
      ? rawCatalogModels.filter(function (m) { return m && typeof m === "object" && typeof m.id === "string"; })
      : [];
    var byId = {};
    catalogModels.forEach(function (m) { byId[m.id] = m; });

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
        supports_tools: m.supports_tools, claim_url: m.claim_url, summary: m.summary,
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
        if (d.billing === undefined) d.billing = m.billing;
        if (d.tiers === undefined) d.tiers = m.tiers;
        if (d.limits === undefined) d.limits = m.limits;
        if (d.direct_url === undefined) d.direct_url = m.direct_url;
        if (d.has_affiliate === undefined) d.has_affiliate = m.has_affiliate;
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

    Promise.all([loadJson("feed.json"), loadJson("catalog.json")]).then(function (results) {
      var feed = results[0], catalog = results[1];
      state.catalog = catalog;
      state.sponsored = feed && Array.isArray(feed.sponsored)
        ? feed.sponsored.filter(function (slot) { return slot && typeof slot === "object"; })
        : [];
      state.deals = buildDeals(feed, catalog);
      var ts = (feed && feed.updated_at) || (catalog && catalog.generated_at);
      els.updated.textContent = ts ? "LAST SWEEP: " + fmtAgo(ts) : "AWAITING FIRST SWEEP";
      renderStatic();
      render();
    });
  }

  init();
})();