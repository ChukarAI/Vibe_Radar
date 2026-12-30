/* Vibe Radar — protected Router feed (Cloudflare Worker, zero runtime deps).
 *
 * The public catalog stays human-facing; Vibe Router fetches the full
 * routing feed from this Worker instead. Secrets are NEVER reflected in
 * error responses. Bindings: RADAR_KV (KV namespace), plus secrets
 * INGEST_TOKEN, CLIENT_BOOTSTRAP_KEY, TOKEN_SIGNING_SECRET.
 *
 * Endpoints:
 *   PUT  /v1/internal/router-feed  ingest (Bearer INGEST_TOKEN)
 *   POST /v1/client/register       bootstrap a Router install
 *   GET  /v1/router-feed           authenticated feed read (ETag + 304)
 *   POST /v1/admin/revoke          revoke a client_token (Bearer INGEST_TOKEN)
 */

const REPLAY_WINDOW_SECS = 300;
const REGISTER_RATE_LIMIT = 5; // per IP per hour
const FEED_RATE_LIMIT = 10; // per client_token per hour

function json(status, obj, extraHeaders = {}) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json", ...extraHeaders },
  });
}

function error(status, code) {
  return json(status, { error: code });
}

function hasSecret(value) {
  return typeof value === "string" && value.length > 0;
}

function timingSafeEqual(a, b) {
  // Fail closed on unset/empty secrets: String(undefined) is the literal
  // "undefined", so coercing here would let "Bearer undefined" authenticate
  // against a Worker whose INGEST_TOKEN secret was never set.
  if (!hasSecret(a) || !hasSecret(b)) return false;
  const ea = new TextEncoder().encode(a);
  const eb = new TextEncoder().encode(b);
  if (ea.length !== eb.length) return false;
  let diff = 0;
  for (let i = 0; i < ea.length; i++) diff |= ea[i] ^ eb[i];
  return diff === 0;
}

async function hmacHex(secret, message) {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(message));
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function sha256Hex(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function randomHex(bytes = 32) {
  const buf = new Uint8Array(bytes);
  crypto.getRandomValues(buf);
  return [...buf].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function validTimestamp(ts, nowSecs) {
  const t = Number(ts);
  return Number.isFinite(t) && Math.abs(nowSecs - t) <= REPLAY_WINDOW_SECS;
}

function bearerToken(request) {
  const auth = request.headers.get("authorization") || "";
  const match = /^Bearer\s+(\S+)$/.exec(auth);
  return match ? match[1] : null;
}

async function rateLimitExceeded(env, key, maxPerHour) {
  const raw = await env.RADAR_KV.get(key);
  const count = raw ? parseInt(raw, 10) || 0 : 0;
  if (count >= maxPerHour) return true;
  await env.RADAR_KV.put(key, String(count + 1), { expirationTtl: 3600 });
  return false;
}

async function handleIngest(request, env) {
  if (!timingSafeEqual(bearerToken(request), env.INGEST_TOKEN)) {
    return error(401, "unauthorized");
  }
  let payload;
  try {
    payload = await request.json();
  } catch {
    return error(400, "invalid_json");
  }
  if (!payload || payload.schema_version !== 2 || typeof payload.sections !== "object") {
    return error(400, "invalid_feed");
  }
  const body = JSON.stringify(payload);
  const etag = await sha256Hex(body);
  await env.RADAR_KV.put("router_feed:latest", body);
  await env.RADAR_KV.put("router_feed:etag", etag);
  return json(200, { ok: true, etag });
}

async function handleRegister(request, env) {
  const ts = request.headers.get("x-vibe-timestamp");
  const nowSecs = Math.floor(Date.now() / 1000);
  if (!validTimestamp(ts, nowSecs)) return error(401, "bad_timestamp");
  let body;
  try {
    body = await request.json();
  } catch {
    return error(400, "invalid_json");
  }
  const installId = body && typeof body.install_id === "string" ? body.install_id : "";
  if (!installId || installId.length > 128) return error(400, "invalid_install_id");
  // Unset/empty bootstrap key must reject cleanly, never reach the HMAC
  // (an empty key throws; a coerced one would be attacker-known).
  if (!hasSecret(env.CLIENT_BOOTSTRAP_KEY)) return error(401, "bad_signature");
  const expected = await hmacHex(
    env.CLIENT_BOOTSTRAP_KEY,
    `POST\n/v1/client/register\n${ts}\n${installId}`,
  );
  const sig = request.headers.get("x-vibe-bootstrap-sig") || "";
  if (!timingSafeEqual(sig, expected)) return error(401, "bad_signature");
  const ip = request.headers.get("cf-connecting-ip") || "unknown";
  if (await rateLimitExceeded(env, `rl:register:${ip}`, REGISTER_RATE_LIMIT)) {
    return error(429, "rate_limited");
  }
  const clientToken = randomHex(32);
  const clientSecret = randomHex(32);
  await env.RADAR_KV.put(
    `client:${clientToken}`,
    JSON.stringify({
      install_id: installId,
      client_secret: clientSecret,
      created_at: nowSecs,
      revoked: false,
    }),
  );
  return json(200, { client_token: clientToken, client_secret: clientSecret });
}

async function handleFeed(request, env) {
  const token = bearerToken(request);
  if (!token) return error(401, "unauthorized");
  const raw = await env.RADAR_KV.get(`client:${token}`);
  if (!raw) return error(401, "unauthorized");
  let client;
  try {
    client = JSON.parse(raw);
  } catch {
    return error(401, "unauthorized");
  }
  if (client.revoked) return error(403, "revoked");
  if (!hasSecret(client.client_secret)) return error(401, "unauthorized");
  const ts = request.headers.get("x-vibe-timestamp");
  const nowSecs = Math.floor(Date.now() / 1000);
  if (!validTimestamp(ts, nowSecs)) return error(401, "bad_timestamp");
  const expected = await hmacHex(
    client.client_secret,
    `GET\n/v1/router-feed\n${ts}`,
  );
  const sig = request.headers.get("x-vibe-signature") || "";
  if (!timingSafeEqual(sig, expected)) return error(403, "bad_signature");
  const hourBucket = Math.floor(nowSecs / 3600);
  if (await rateLimitExceeded(env, `rl:feed:${token}:${hourBucket}`, FEED_RATE_LIMIT)) {
    return error(429, "rate_limited");
  }
  const body = await env.RADAR_KV.get("router_feed:latest");
  const etag = await env.RADAR_KV.get("router_feed:etag");
  if (!body) return error(404, "no_feed");
  const headers = {
    ETag: `"${etag || ""}"`,
    "Cache-Control": "private, no-store",
  };
  const ifNoneMatch = request.headers.get("if-none-match");
  if (ifNoneMatch && etag && ifNoneMatch.replace(/"/g, "") === etag) {
    return new Response(null, { status: 304, headers });
  }
  return new Response(body, { status: 200, headers: { ...headers, "content-type": "application/json" } });
}

async function handleRevoke(request, env) {
  if (!timingSafeEqual(bearerToken(request), env.INGEST_TOKEN)) {
    return error(401, "unauthorized");
  }
  let body;
  try {
    body = await request.json();
  } catch {
    return error(400, "invalid_json");
  }
  const token = body && typeof body.client_token === "string" ? body.client_token : "";
  if (!token) return error(400, "invalid_token");
  const raw = await env.RADAR_KV.get(`client:${token}`);
  if (!raw) return error(404, "not_found");
  let client;
  try {
    client = JSON.parse(raw);
  } catch {
    return error(404, "not_found");
  }
  client.revoked = true;
  await env.RADAR_KV.put(`client:${token}`, JSON.stringify(client));
  return json(200, { ok: true });
}

async function handleRequest(request, env) {
  const url = new URL(request.url);
  const path = url.pathname;
  if (request.method === "PUT" && path === "/v1/internal/router-feed") {
    return handleIngest(request, env);
  }
  if (request.method === "POST" && path === "/v1/client/register") {
    return handleRegister(request, env);
  }
  if (request.method === "GET" && path === "/v1/router-feed") {
    return handleFeed(request, env);
  }
  if (request.method === "POST" && path === "/v1/admin/revoke") {
    return handleRevoke(request, env);
  }
  return error(404, "not_found");
}

export default { fetch: handleRequest };
export { handleRequest, hmacHex, sha256Hex, timingSafeEqual, validTimestamp };
