# Vibe Radar — Protected Router Feed Worker

Cloudflare Worker (zero runtime dependencies, Web Crypto only) that serves
the full routing feed (`schema_version: 2`) to authenticated Vibe Router
installs. The public catalog stays human-facing; Router migrates to this
endpoint once it is live.

## Setup

```bash
cd worker
npm install -g wrangler   # or: npx wrangler
wrangler kv namespace create RADAR_KV
# copy the printed id into wrangler.toml (RADAR_KV binding)

wrangler secret put INGEST_TOKEN           # shared secret Radar uses to PUT the feed
wrangler secret put CLIENT_BOOTSTRAP_KEY   # HMAC key for client registration
wrangler secret put TOKEN_SIGNING_SECRET   # reserved for future signed manifests
wrangler deploy
```

Use long random values (e.g. `openssl rand -hex 32`). Never commit them.

## Radar side

In the `ChukarAI/Vibe_Radar` repo, set:

- **Variable** `RADAR_WORKER_URL` — e.g. `https://vibe-radar-router-feed.<you>.workers.dev`
- **Secret** `RADAR_INGEST_TOKEN` — same value as the Worker secret
- **Variable** `PUBLIC_STRIP_ROUTER_FEED` — `0` (default, public catalog keeps
  routing fields) or `1` (public catalog omits `base_url`/`wire_format`
  once Router has migrated)

Every sweep then `PUT /v1/internal/router-feed` after writing the catalog.
Unset configuration logs a skip and changes nothing.

## Endpoints

| Method | Path | Auth |
|---|---|---|
| `PUT` | `/v1/internal/router-feed` | `Bearer <INGEST_TOKEN>`; body must have `schema_version: 2` + `sections` |
| `POST` | `/v1/client/register` | `X-Vibe-Timestamp` (±300s) + `X-Vibe-Bootstrap-Sig` = HMAC-SHA256 of `POST\n/v1/client/register\n<ts>\n<install_id>` with `CLIENT_BOOTSTRAP_KEY`; body `{install_id}`; max 5 registrations/IP/hour |
| `GET` | `/v1/router-feed` | `Bearer <client_token>`, `X-Vibe-Timestamp` (±300s), `X-Vibe-Signature` = HMAC-SHA256 of `GET\n/v1/router-feed\n<ts>` with the install's `client_secret`; max 10 req/token/hour; `If-None-Match` → `304`; always `Cache-Control: private, no-store` |
| `POST` | `/v1/admin/revoke` | `Bearer <INGEST_TOKEN>`; body `{client_token}` |

All other paths return `404`. Error responses never reflect secrets.

## Tests

```bash
node --test worker/test_worker.mjs
node --check worker/src/index.js
```

The test suite uses a mocked in-memory KV and Node's `crypto` for HMACs.
