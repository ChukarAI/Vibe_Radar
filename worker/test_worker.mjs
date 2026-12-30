/* Node tests for the protected Router feed Worker (mocked KV).
 * Run: node --test worker/test_worker.mjs
 */
import { describe, it, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { handleRequest, timingSafeEqual } from "./src/index.js";

const ENV = {
  INGEST_TOKEN: "ingest-secret",
  CLIENT_BOOTSTRAP_KEY: "bootstrap-secret",
  TOKEN_SIGNING_SECRET: "signing-secret",
};

class MockKV {
  constructor() { this.store = new Map(); }
  async get(key) { return this.store.has(key) ? this.store.get(key) : null; }
  async put(key, value) { this.store.set(key, value); }
  async delete(key) { this.store.delete(key); }
}

function makeEnv() {
  return { ...ENV, RADAR_KV: new MockKV() };
}

function hmac(secret, message) {
  return createHmac("sha256", secret).update(message).digest("hex");
}

async function call(env, method, path, { headers = {}, body = null } = {}) {
  const init = { method, headers: new Headers(headers) };
  if (body !== null) init.body = JSON.stringify(body);
  const req = new Request(`https://worker.test${path}`, init);
  return handleRequest(req, env);
}

const FEED = {
  schema_version: 2,
  generated_at: 1764672000,
  updated_at: "2026-12-02T08:00:00Z",
  sections: { free: [], offers: [] },
  legacy_openrouter_models: [],
  keyless_endpoints: [],
};

async function ingest(env) {
  const res = await call(env, "PUT", "/v1/internal/router-feed", {
    headers: { authorization: "Bearer ingest-secret" },
    body: FEED,
  });
  assert.equal(res.status, 200);
  return res.json();
}

async function register(env, installId = "install-1") {
  const ts = String(Math.floor(Date.now() / 1000));
  const sig = hmac(ENV.CLIENT_BOOTSTRAP_KEY,
    `POST\n/v1/client/register\n${ts}\n${installId}`);
  const res = await call(env, "POST", "/v1/client/register", {
    headers: { "x-vibe-timestamp": ts, "x-vibe-bootstrap-sig": sig },
    body: { install_id: installId },
  });
  if (res.status !== 200) assert.fail(await res.text());
  return res.json();
}

async function fetchFeed(env, token, secret, { ifNoneMatch = null } = {}) {
  const ts = String(Math.floor(Date.now() / 1000));
  const sig = hmac(secret, `GET\n/v1/router-feed\n${ts}`);
  const headers = {
    authorization: `Bearer ${token}`,
    "x-vibe-timestamp": ts,
    "x-vibe-signature": sig,
  };
  if (ifNoneMatch) headers["if-none-match"] = ifNoneMatch;
  return call(env, "GET", "/v1/router-feed", { headers });
}

describe("ingest", () => {
  it("rejects a wrong ingest token", async () => {
    const env = makeEnv();
    const res = await call(env, "PUT", "/v1/internal/router-feed", {
      headers: { authorization: "Bearer nope" },
      body: FEED,
    });
    assert.equal(res.status, 401);
    assert.ok(!(await res.text()).includes("ingest-secret"));
  });

  it("rejects a bad schema_version", async () => {
    const env = makeEnv();
    const res = await call(env, "PUT", "/v1/internal/router-feed", {
      headers: { authorization: "Bearer ingest-secret" },
      body: { schema_version: 1, sections: {} },
    });
    assert.equal(res.status, 400);
  });

  it("stores the feed and its sha256 etag", async () => {
    const env = makeEnv();
    const { etag } = await ingest(env);
    assert.equal(typeof etag, "string");
    assert.equal(etag.length, 64);
    assert.equal(await env.RADAR_KV.get("router_feed:etag"), etag);
    assert.equal(JSON.parse(await env.RADAR_KV.get("router_feed:latest")).schema_version, 2);
  });
});

describe("unset secrets fail closed", () => {
  it("timingSafeEqual never coerces null/undefined/empty into a match", () => {
    assert.equal(timingSafeEqual("undefined", undefined), false);
    assert.equal(timingSafeEqual(null, "null"), false);
    assert.equal(timingSafeEqual("", ""), false);
    assert.equal(timingSafeEqual("secret", "secret"), true);
    assert.equal(timingSafeEqual("secret", "secreu"), false);
  });

  it("ingest rejects Bearer undefined when INGEST_TOKEN is unset or empty", async () => {
    for (const secret of [undefined, ""]) {
      const env = makeEnv();
      env.INGEST_TOKEN = secret;
      const res = await call(env, "PUT", "/v1/internal/router-feed", {
        headers: { authorization: "Bearer undefined" },
        body: FEED,
      });
      assert.equal(res.status, 401);
      assert.equal(await env.RADAR_KV.get("router_feed:latest"), null);
    }
  });

  it("revoke rejects Bearer undefined when INGEST_TOKEN is unset", async () => {
    const env = makeEnv();
    env.INGEST_TOKEN = undefined;
    const res = await call(env, "POST", "/v1/admin/revoke", {
      headers: { authorization: "Bearer undefined" },
      body: { client_token: "0".repeat(64) },
    });
    assert.equal(res.status, 401); // not 404: auth must not pass
  });

  it("register rejects cleanly when CLIENT_BOOTSTRAP_KEY is unset or empty", async () => {
    for (const secret of [undefined, ""]) {
      const env = makeEnv();
      env.CLIENT_BOOTSTRAP_KEY = secret;
      const ts = String(Math.floor(Date.now() / 1000));
      const sig = hmac("undefined", `POST\n/v1/client/register\n${ts}\ninstall-x`);
      const res = await call(env, "POST", "/v1/client/register", {
        headers: { "x-vibe-timestamp": ts, "x-vibe-bootstrap-sig": sig },
        body: { install_id: "install-x" },
      });
      assert.equal(res.status, 401);
      assert.equal(env.RADAR_KV.store.size, 0);
    }
  });

  it("feed rejects a client record with no client_secret", async () => {
    const env = makeEnv();
    const token = "a".repeat(64);
    await env.RADAR_KV.put(`client:${token}`,
      JSON.stringify({ install_id: "i", revoked: false }));
    const res = await fetchFeed(env, token, "undefined");
    assert.equal(res.status, 401);
  });
});

describe("register", () => {
  it("issues a client token + secret on a valid bootstrap signature", async () => {
    const env = makeEnv();
    const { client_token, client_secret } = await register(env);
    assert.equal(client_token.length, 64);
    assert.equal(client_secret.length, 64);
    const stored = JSON.parse(await env.RADAR_KV.get(`client:${client_token}`));
    assert.equal(stored.install_id, "install-1");
    assert.equal(stored.revoked, false);
  });

  it("rejects a bad bootstrap signature and a stale timestamp", async () => {
    const env = makeEnv();
    const ts = String(Math.floor(Date.now() / 1000));
    const bad = await call(env, "POST", "/v1/client/register", {
      headers: { "x-vibe-timestamp": ts, "x-vibe-bootstrap-sig": "deadbeef" },
      body: { install_id: "i" },
    });
    assert.equal(bad.status, 401);
    const stale = await call(env, "POST", "/v1/client/register", {
      headers: {
        "x-vibe-timestamp": String(Math.floor(Date.now() / 1000) - 3600),
        "x-vibe-bootstrap-sig": hmac(ENV.CLIENT_BOOTSTRAP_KEY, "x"),
      },
      body: { install_id: "i" },
    });
    assert.equal(stale.status, 401);
  });

  it("rate-limits registrations to 5 per IP per hour", async () => {
    const env = makeEnv();
    for (let i = 0; i < 5; i++) await register(env, `install-${i}`);
    const ts = String(Math.floor(Date.now() / 1000));
    const sig = hmac(ENV.CLIENT_BOOTSTRAP_KEY,
      `POST\n/v1/client/register\n${ts}\ninstall-6`);
    const res = await call(env, "POST", "/v1/client/register", {
      headers: {
        "x-vibe-timestamp": ts,
        "x-vibe-bootstrap-sig": sig,
      },
      body: { install_id: "install-6" },
    });
    // The helper sends no cf-connecting-ip, so all six share the
    // "unknown" IP bucket — the 6th registration hits the limit.
    assert.equal(res.status, 429);
  });
});

describe("feed read", () => {
  it("serves the feed with etag, honours If-None-Match, private no-store", async () => {
    const env = makeEnv();
    const { etag } = await ingest(env);
    const { client_token, client_secret } = await register(env);
    const res = await fetchFeed(env, client_token, client_secret);
    assert.equal(res.status, 200);
    assert.equal(res.headers.get("etag"), `"${etag}"`);
    assert.equal(res.headers.get("cache-control"), "private, no-store");
    assert.equal((await res.json()).schema_version, 2);
    const cached = await fetchFeed(env, client_token, client_secret,
      { ifNoneMatch: `"${etag}"` });
    assert.equal(cached.status, 304);
  });

  it("rejects unknown tokens, bad signatures, and revoked clients", async () => {
    const env = makeEnv();
    await ingest(env);
    const { client_token, client_secret } = await register(env);
    const unknown = await fetchFeed(env, "0".repeat(64), client_secret);
    assert.equal(unknown.status, 401);
    const ts = String(Math.floor(Date.now() / 1000));
    const badSig = await call(env, "GET", "/v1/router-feed", {
      headers: {
        authorization: `Bearer ${client_token}`,
        "x-vibe-timestamp": ts,
        "x-vibe-signature": "deadbeef",
      },
    });
    assert.equal(badSig.status, 403);
    const revoked = await call(env, "POST", "/v1/admin/revoke", {
      headers: { authorization: "Bearer ingest-secret" },
      body: { client_token },
    });
    assert.equal(revoked.status, 200);
    const after = await fetchFeed(env, client_token, client_secret);
    assert.equal(after.status, 403);
  });

  it("rate-limits feed reads to 10 per token per hour", async () => {
    const env = makeEnv();
    await ingest(env);
    const { client_token, client_secret } = await register(env);
    let last;
    for (let i = 0; i < 11; i++) {
      last = await fetchFeed(env, client_token, client_secret);
    }
    assert.equal(last.status, 429);
  });

  it("returns 404 when no feed has been ingested", async () => {
    const env = makeEnv();
    const { client_token, client_secret } = await register(env);
    const res = await fetchFeed(env, client_token, client_secret);
    assert.equal(res.status, 404);
  });
});

describe("admin", () => {
  it("rejects revoke with a wrong token and 404s unknown clients", async () => {
    const env = makeEnv();
    const wrong = await call(env, "POST", "/v1/admin/revoke", {
      headers: { authorization: "Bearer nope" },
      body: { client_token: "0".repeat(64) },
    });
    assert.equal(wrong.status, 401);
    const missing = await call(env, "POST", "/v1/admin/revoke", {
      headers: { authorization: "Bearer ingest-secret" },
      body: { client_token: "0".repeat(64) },
    });
    assert.equal(missing.status, 404);
  });

  it("returns 404 for unknown paths", async () => {
    const env = makeEnv();
    const res = await call(env, "GET", "/nope", {});
    assert.equal(res.status, 404);
  });
});
