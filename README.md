# Vibe Radar

Automated AI **free-tier & promo discovery pipeline**. Every 3 hours it scans
OpenRouter, Hacker News, provider blogs, Reddit, and an optional X list, extracts
deals with Gemini, and live-verifies free models across dozens of providers with
real API probes. It publishes a machine-readable catalog (`docs/catalog.json`,
consumed by Vibe Router), a static web portal, and Telegram/X deal cards. A
separate `infra_catalog[]` section tracks researched free server/container
options for agent workloads.

License: **Apache-2.0** · Pipeline: GitHub Actions (`0 */3 * * *`) · Portal: [chukarai.github.io/Vibe_Radar](https://chukarai.github.io/Vibe_Radar/) (GitHub Pages, zero dependencies)

## Architecture

```
 ┌────────────┐   ┌──────────────┐   ┌────────────┐   ┌──────────────┐
 │  sources   │──▶│  extractor   │──▶│  verifier  │──▶│  publishers  │
 │ OpenRouter │   │ keyword gate │   │ live probe │   │ catalog.json │
 │ HN Algolia │   │ seen.json    │   │ max_tokens │   │ feed.json    │
 │ RSS feeds  │   │ 7d cooldown  │   │ 5 + tools  │   │ Telegram     │
 │ Reddit     │   │ Gemini JSON  │   │ lifecycle  │   │ X (digest)   │
 │ X list     │   │ allowlist    │   │ expiry     │   │              │
 └────────────┘   └──────────────┘   └────────────┘   └──────────────┘
```

- **`src/sources.py`** — polls `openrouter.ai/api/v1/models` for `:free` models (real
  `context_length` + tool support), HN Algolia `search_by_date`, official provider RSS,
  Reddit JSON (custom UA, graceful `429/403` fallback), and an optional focused X list
  via `twikit`. Every source is non-fatal.
- **`src/extractor.py`** — fast keyword/regex pre-filter, dedup against `state/seen.json`
  (post IDs + 7-day `provider:model_id` entity cooldown), then `google-genai` with the
  fallback chain `gemini-3.8-flash → gemini-3.7-flash → gemini-3.5-flash-lite →
  gemini-2.5-flash`, forced `application/json` schema output, domain-allowlist
  validation against prompt injection, and social drafts capped at 240 chars.
- **`src/verifier.py`** — before publishing a routable model, sends a minimal probe
  (`max_tokens: 5`) plus a small tool-call check to confirm HTTP 200 and accurate
  `supports_tools`. Re-verifies the whole catalog each run; dead/paid models are
  removed and marked `expired` in `docs/feed.json`. Transient failures get 3 strikes.
- **`src/multi.py` + `src/adapters/`** — per-provider discovery and live probing
  beyond OpenRouter: stated-metadata harvest from each provider's `/models`
  payload, identity checks (does the echoed model match the requested one?),
  strike-based expiry, account-gate handling, and the `providers_catalog[]`
  section. Providers without a configured key sync their public catalog as
  `catalog_listed` instead of being probed.
- **`src/publishers.py`** — applies affiliate params from `affiliates.json`, writes
  `docs/catalog.json` and `docs/feed.json`, posts Telegram deal cards, and posts
  to X — bundling into a single digest when more than 2 deals land in one run.
  Before writing, `audit_catalog()` hard-checks the exact object (duplicate ids,
  free/price consistency, rating-without-source, stale summary clauses, health
  stamp pairing); a failed audit fails the sweep instead of replacing the last
  good catalog.
- **`docs/`** — zero-dependency static portal: dark/yellow industrial theme, live
  search, filters (Active / Free Tier / Credits / Vibe Routable / Expired), copyable
  model IDs, sponsored slots.

## Setup

1. **Create the repo** and push this tree to `main`.
2. **Secrets** (Settings → Secrets and variables → Actions):

   | Secret | Required | Purpose |
   |---|---|---|
   | `GEMINI_API_KEY` | yes | Deal extraction (Google AI Studio key) |
   | `OPENROUTER_API_KEY` | yes | Live model probes (free key works) |
   | `TELEGRAM_BOT_TOKEN` | no | Telegram deal cards |
   | `TELEGRAM_CHAT_ID` | no | Target chat/channel for the bot |
   | `TWITTER_AUTH_TOKEN` | no | X read (list) + write (posts) via twikit cookies |
   | `TWITTER_CT0` | no | X cookie companion to `auth_token` |
   | `X_PROXY_URL` | no | Proxy for X traffic (e.g. `http://user:pass@host:port`) |
   | `X_LIST_ID` | no | Focused X List to poll for deal signals |
   | per-provider keys (e.g. `GROQ_API_KEY`, `NVIDIA_API_KEY`) | no | Live-probe that provider; without a key it syncs as `catalog_listed` where a public catalog exists |

   Missing optional secrets simply disable that channel; the pipeline never fails on them.
3. **GitHub Pages**: Settings → Pages → Deploy from branch → `main` / `docs`.
4. **Enable Actions**. The sweep runs every 3 hours; trigger manually via
   *Run workflow* (`workflow_dispatch`).

## Local run

```bash
pip install -r requirements.txt
export GEMINI_API_KEY=... OPENROUTER_API_KEY=...
python -m src.main
```

Outputs land in `docs/catalog.json`, `docs/feed.json`, and `state/seen.json`.
Serve the portal with any static server, e.g. `python -m http.server -d docs 8000`.

## Affiliates & sponsored slots

`affiliates.json`:

```json
{
  "url_params": {
    "openrouter.ai": { "ref": "your-code" }
  },
  "sponsored": [
    { "title": "Your Sponsor", "url": "https://sponsor.example", "description": "Pitch line." }
  ]
}
```

`url_params` keys are domains (subdomains match); params are merged into outbound
claim URLs without overwriting existing query params. `sponsored` entries render as
clearly labeled cards at the top of the portal.

## Data contracts

All timestamps are Unix epoch seconds (UTC) unless noted. Unknown values are
`null` (or `0` for `context_length`) — never invented. Schema changes are
additive: consumers must ignore fields they do not know.

### `docs/catalog.json`

Top level: `generated_at`, `updated_at`, `provider_models[]`,
`keyless_endpoints[]`, `providers_catalog[]`, `infra_catalog[]`, `providers[]`,
`daily_free_chain[]`.

- **`provider_models[]`** — OpenRouter `:free` models only, live-probed each
  sweep. Entries carry `id`, `canonical_id`, `context_length`, `supports_tools`,
  `supports_vision`, `free`, `price_micros`, `billing`, `limits`, `tiers`,
  `claim_url`, `summary`, `added_at`, `last_verified`, plus the health,
  latency, and benchmark fields below.
- **`keyless_endpoints[]`** — endpoints usable with no API key at all
  (`name`, `provider_id`, `base_url`, `check_url`, `models[]`); each
  model's identity/health/latency evidence and its `billing` / `limits`
  / `tiers` / `category` / `added_at` are its own provider's, never
  borrowed from another provider serving the same model id (e.g. Kilo's
  documented anonymous `rph` cap travels with its keyless models). Each
  endpoint also carries an explicit `status` (`live` iff a working model
  is published, else `down`), its probe stamp (`last_probe_at`,
  `last_probe_outcome`, `last_probe_ok_at`), and `last_verified` (when a
  model last actually worked; on a `down` endpoint it equals the last ok
  probe, or `null` when none is on record — a reachable model list alone
  never refreshes it). An endpoint whose models all died stays as an
  empty `down` tombstone and is re-probed every sweep, so recovery is
  automatic. Internal probe-accumulation state (`model_health` /
  `model_metadata`) is never published here or in the Router feed; it
  lives in `state/seen.json` (`keyless_state`), and the evidence it
  accumulates publishes on the model copies themselves.
- **`providers_catalog[]`** — every tracked provider: `provider_id`, `name`,
  `base_url` (a template for the consumer's own account: a `{account}`
  segment, e.g. Cloudflare Workers AI, is replaced with the consumer's
  own account id — Radar never publishes its own), `claim_url`,
  `wire_format` (the API wire at `base_url`: `openai_compat` for a
  plain OpenAI-compatible chat API, `cloudflare_workers_ai` for
  Cloudflare Workers AI with its account-templated base URL and
  `@cf/` model ids — a consumer must not assume every `base_url`
  speaks the same wire), `requires_key`, `trust_tier` (`A`/`B`/`C`),
  `access_section` (`truly_free` / `card_or_deposit` / `credits_only`),
  `verification_status` (`live_probed` = a model has answered a real
  probe, provider `last_probe_ok_at` or per-model evidence behind it;
  `catalog_listed` = no ok probe yet, whether never probed or every
  probe so far ended auth / account-gated / not-free — the health
  stamp says which; `stale` = no successful discovery and no ok probe
  for over 7 days, models cleared, and the status stays `stale` until
  discovery or an ok probe recovers — the entry stays so recovery is
  automatic),
  `last_discovery_at` (refreshed only when the provider's primary
  catalog fetch answers 200 — a fixed model set alone never refreshes
  it, so a dead upstream ages honestly; models survive a stale
  discovery stamp while ok-probe evidence is fresh), and the
  provider health stamp `last_probe_at` / `last_probe_outcome` /
  `last_probe_ok_at` (when this provider last answered a real probe, how
  that attempt ended — `ok` / `transient` / `auth` / `dead`, plus
  `account_gated` when the account itself is gated and `not_free` when a
  promo-watch probe answered but no free promo is live — and when a probe
  last succeeded; the stamp answers "is this provider answering", so a
  single failed probe does not overwrite fresh (<24h) ok evidence while
  published models exist — per-model failures live on the model stamps —
  and a failure outcome here means nothing is published or the last ok
  aged out; all `null` for never-probed catalog-only offers, whose
  freshness is `last_discovery_at`), `models[]`.
- **`infra_catalog[]`** — researched free server/container options:
  `id`, `name`, `rank`, `viable` (`true` = researched usable with no
  card and no KYC, so `card` and `kyc` are both stated `false`;
  `null` = conditional, e.g. an unstated card rule), `vcpu`, `ram_mb`,
  `storage_gb`, `sleep`,
  `wake`, `monthly_limit`, `card`, `kyc`, `phone`, `commercial`, `claim_url`,
  `checked_at`, `verification` (currently `researched_unverified` — no
  real-deploy probe has run yet), plus the runtime shape an on/off
  button needs: `wake_mechanism` (`http_wake` = an inbound HTTP request
  wakes it, `api_resume` = the host API resumes/pauses it and its token
  belongs in the user's own worker, `polling` = outbound traffic keeps
  it awake but cannot revive it, `always_on`, `alarm`; `null` =
  unknown or not a host, e.g. a data layer), `quota_kind`
  (`recurring` = allowance resets, `one_time` = a fuel tank that runs
  out, `null` = unknown), `max_session_minutes` (continuous-run cap or
  `null`), and `sanctions_clause` (`true` = a country-eligibility
  clause was seen, check your own country; `null` = unchecked, never a
  clearance and never an exclusion).
- **`providers[]`** — compact OpenRouter routing view (`id`, `base_url`,
  `models[]` with `context` / `supports_tools` / `role_hint`).
- **`daily_free_chain[]`** — ordered `openrouter/<model-id>` fallback chain,
  alias-deduped: a rolling alias (`~z-ai/glm-latest:free`) is omitted when a
  concrete same-vendor sibling (`z-ai/glm-5.3:free`) is already in the chain,
  so a fallback walk never tries the same underlying model twice. The alias
  itself stays in `provider_models` / `providers_catalog` as a real route.
  Order is the walk order: proven `quality_score` descending first, models
  with no benchmark row behind every proven one, ties and the unproven tail
  by `success_rate` descending then `latency_p50_ms` ascending.

Model entries (in `provider_models`, `providers_catalog[].models`, and
`keyless_endpoints[].models`, as applicable) carry:

- Identity: `id`, `canonical_id` (same underlying model folds to one id across
  providers; dash-normalized, so version dots/colons fold: `glm-4.7-flash`
  and `glm-4-7-flash` are both `glm-4-7-flash`), `is_alias` (`true` for rolling `~vendor/model-latest` routes,
  which carry no benchmark tier), `canonical_siblings` (other route ids in
  the same provider with the same `canonical_id` — e.g. a zero-priced bare
  id plus its vendor `:free` route; both stay published as real routes, a
  fallback walk should dedupe per provider+canonical), `identity` (`verified` / `suspect` / `unknown`),
  `identity_checked_at`, `identity_attempted_at`, `identity_phase2_at`
  (last conclusive Phase 2 canary run on Tier B/C gateways; `null` =
  never conclusively checked — Phase 1 echo verification re-stamps
  `identity_checked_at` on every ok probe, so the onboarding + weekly
  Phase 2 cadence keys on `identity_phase2_at`, never on
  `identity_checked_at`, and a Phase 1 echo match never clears a
  Phase 2 `suspect` verdict inside its recheck window),
  `identity_notes`,
  `upstream_listed` (fixed-set models
  only: `true`/`false` when the provider's `/models` was fetched, `null` when
  unknown — unknown is never published as delisted),
  `upstream_delisted_since` (set exactly while `upstream_listed` is
  `false`: the first sweep that observed the fixed id delisted, so a
  one-sweep glitch and a week-long delisting never read the same;
  a fresh `true` clears it, an unknown sweep keeps the last verdict
  and its stamp, and delisting alone never deletes a model — an
  unlisted id can still answer probes, as Z.ai's flash ids do).
- Stated metadata, harvested from provider payloads: `context_length`,
  `supports_tools`, `supports_vision` (`null` = provider does not state it),
  `role_hint` (`chat` / `vision` / `code`, derived from the model id;
  a stated `supports_vision: false` on the route overrides a
  name-derived `vision` role, so the two never contradict).
- Pricing/access: `free`, `price_micros`, `billing`
  (`offer_type`, `requires_card`, `requires_deposit`, …; billing never
  contradicts the provider's `access_section` — a `credits_only`
  provider's models state `offer_type: free_credits`, a `truly_free`
  model never states a card/deposit requirement, and `null` means
  unpublished, never a clearance; OpenRouter `:free` models always
  state `requires_card: false` / `requires_deposit: false`, the
  docs-verified Free-plan terms — buying credits is optional and
  only raises the daily cap), `limits`
  (`limit_basis` — what the quota is counted in: `requests` /
  `tokens` / `both` / `credits`, or `unknown` when unstated; a
  `both` basis beside only request numbers states a token cap whose
  numeric value is unpublished, never unlimited, and a `credits`
  basis means an `rpm` beside it is not a request quota —
  `rpm`/`rph`/`rpd`/`rpw`/`rpmo`/`tpm`/`tpd`/`tpw`/`tpmo`/`concurrency`,
  `grant_tokens_total` for a one-time token grant, `reset_window`,
  `limit_source` (`docs` / `reported` / `measured`; a source always
  sources something present — `measured` only beside a numeric limit
  the probe headers actually gave, never over an all-null record;
  stated basis/reset/note with unpublished numbers keeps its source),
  and `limit_note` for scope the numbers cannot carry —
  e.g. an hourly cap documented for anonymous per-IP callers only),
  `tiers[]`.
- Health, from real probes: `last_verified`, `last_probe_at`,
  `last_probe_outcome` (`ok` / `transient` / `auth` / `dead`),
  `probe_ok`, `probe_total`, `success_rate`, `latency_ms` (the most
  recent measured probe latency), `latency_measured_at` (when that
  measurement was taken), `latency_samples` (the rolling window of
  last 20 probe latencies, oldest first), `latency_p50_ms` (median of
  that window), and `samples` (the window size the p50 rests on —
  equal to `len(latency_samples)`, or one more when the window is
  empty and the p50 falls back to the single `latency_ms`; it is
  never the all-time `probe_total`, so a one-sample p50 never reads
  as a well-measured one). Models that were never probed keep these
  `null`/`0`/`[]`.
  Identity canary chat calls count as probes here too: a conclusive
  identity run stamps `ok` health at `identity_checked_at`, and an
  all-failed run stamps its failure outcome — health never silently
  ages while identity attempts are running. Canary providers
  (Cloudflare, Gemini) probe one model a day and publish the whole
  discovered catalog on a healthy canary, but per-model
  `identity`/`last_verified` only ever claim what that model's own
  probes proved; unprobed models keep their older verdict and
  timestamp, or `unknown`/`null` when never probed. A model kept
  published inside its strike grace after a failed probe does not
  gain a fresh `last_verified` from that probe — only an `ok` probe
  stamps it.
- Benchmarks, each with its source: `tier`, `quality_score` + `quality_source`,
  `coding_rating` + `coding_source`, `webdev_rating` + `webdev_source`.
  `quality_score` is an Elo expected score in (0, 1) against a fixed 1400
  anchor (LMArena overall, or Epoch ECI calibrated onto that scale when
  `quality_source` names Epoch); `tier` is its band (strong / standard /
  weak) and never publishes without the score and source behind it.
  Coding/webdev ratings are separate raw scales, not blended into quality.

### `docs/feed.json`

`{ updated_at, deals[], sponsored[] }`. Deals keep `status`
(`active` / `expired`), `expired_at`, and `reason` for the portal history:
the key is present on every deal, `null` while active and one of
`probe_dead` / `repeated_failures` / `endpoint_down` / `promo_ended` /
`superseded` / `stale_45d` / `expired` once expired.
A routable deal whose model is still live in `provider_models` never
expires on age: its expiry is probe-driven. The 45-day stale rule
(`reason: stale_45d`) applies only to non-routable promo deals and to
routable deals whose model has left the catalog.
When the source states an explicit end date, the deal carries it as
`valid_until` (epoch, end of that UTC day; `null` when unstated, never
inferred). An active deal past its `valid_until` expires with
`reason: promo_ended` on the next sweep instead of staying active until
the stale rule; a routable model still live in `provider_models` is
exempt (probe-driven expiry). Deals already past their stated end at
extraction time are dropped, never announced.
One-time-credit providers surface here too, not only truly-free/daily
ones: each `credits_only` provider carrying a stated
`grant_tokens_total` gets one provider-level `deal_type: credits`
deal (never per-model spam), labelled one-time with the grant size,
model count, verification status, and claim link, and never implying
a recurring free tier. The same deal is announced once on the
configured announcement channels (Telegram/Discord/X/Bluesky, all
off until credentials are set); dedupe signatures in
`state/seen.json` (`credit_offers_announced`) keep repeat sweeps
silent while a new granted model or changed grant announces once.
In the protected Router feed these providers sit in `offers` with
`access_section`, `verification_status`, `claim_url`, `billing`, and
the full `limits` (including `grant_tokens_total` and `limit_note`)
intact, `free: false` and `price_micros: null`; an audit fails the
sweep if an offer or its grant is stripped.
A routable OpenRouter deal's `limits` are the same docs-verified :free
limits its catalog entry carries (never all-null), and its `billing`
states the same no-card/no-deposit terms; non-routable deals keep
their own reported limits and billing. An active routable deal's
`supports_tools` / `supports_vision` / `context_length` (and the generated summary/social
clause) mirror its live `provider_models` entry, so a probe flipping
tool support after announcement never leaves the feed claiming the
old value; expired deals keep their announcement-time claim.
A provider-level credits deal claims `context_length` /
`supports_tools` / `supports_vision` only when every granted model states the same
value; mixed or unstated publishes `0` / `null` (unstated tools is
never coerced to `false`). Its feed key is always
`<provider>:credits` (`model_id` empty, granted ids in the summary)
whatever the granted-model count, and a superseded record of the
same grant expires instead of double-claiming beside it. An
extractor deal claiming grant tokens for a provider that already
has that credits deal is the same signup grant seen from a post:
it is dropped before the feed and announcement channels, any
persisted copy expires as `superseded`, and the feed audit rejects
the shape (a separate promo claiming no grant is untouched). Grant
scope wording (`per model` vs `per account`) is claimed only when
every granted model's `limit_note` states it, never inferred from
the model count. Every feed record, including one created by an
expiry before the deal was ever announced, carries the full field
set (`category` / `context_length` / `supports_tools` /
`supports_vision` / `source` / `social_post`, honest `0` / `null` / `""` when unstated); the sweep
repairs thinner legacy records and its audit rejects a missing
field. On the portal, a keyless endpoint card shows each model's
own identity badge and a suspect count in its header, so a live
endpoint whose models are mostly identity-suspect never renders as
plainly verified.

### `state/seen.json`

Post-ID dedup (30-day retention), entity cooldowns (7 days),
transient-failure strike counters, baseline/keyless lifecycle markers,
one-time-credit announcement dedupe signatures, and internal keyless
probe state (`keyless_state`: per-endpoint `model_health` counters /
latency window and `model_metadata` stated flags, hydrated before
probing and harvested back after; never published).

## Safety notes

- Post content is treated as untrusted data by the extractor; every LLM-produced
  URL in the claim, summary, or social draft must match the domain allowlist in
  `src/config.py` or the deal is dropped.
- New routable deals are published only after a successful live probe; missing
  keys, auth failures, and transient probe failures hold them for retry.
- X access uses your own account cookies; automate responsibly and respect X rate
  limits — all X errors are non-fatal and the digest bundling avoids spam flags.
- Deals are auto-extracted and probe-verified, but provider terms change; verify
  before relying on any offer.

## License

Apache-2.0 — see [LICENSE](LICENSE).