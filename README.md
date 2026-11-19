# Vibe Radar

Automated AI **free-tier & promo discovery pipeline**. Scans OpenRouter, Hacker News,
provider blogs, Reddit, and an optional X list every 3 hours, extracts deals with
Gemini, live-verifies them with real API probes, and fans out to a static web portal,
Telegram, and X.

License: **Apache-2.0** · Pipeline: GitHub Actions (`0 */3 * * *`) · Portal: GitHub Pages (zero dependencies)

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
- **`src/publishers.py`** — applies affiliate params from `affiliates.json`, writes
  `docs/catalog.json` (`provider_models` + `keyless_endpoints`, consumable by Vibe
  Router) and `docs/feed.json`, posts Telegram deal cards, and posts to X — bundling
  into a single digest when more than 2 deals land in one run.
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

- `docs/catalog.json` — `{ generated_at, provider_models[], keyless_endpoints[] }`.
  `provider_models` entries carry `id` (OpenRouter `:free` id), `context_length`,
  `supports_tools`, `claim_url`, `added_at`, `last_verified`.
- `docs/feed.json` — `{ updated_at, deals[], sponsored[] }`. Deals keep `status`
  (`active` / `expired`), `expired_at`, and expiry `reason` for the portal history.
- `state/seen.json` — post-ID dedup (30-day retention), entity cooldowns (7 days),
  transient-failure strike counters, and baseline/keyless lifecycle markers.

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