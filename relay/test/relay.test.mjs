import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";

import { handleRequest } from "../src/index.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const SCHEMA_SQL = readFileSync(join(__dirname, "../schema.sql"), "utf8");
const ADMIN_TOKEN = "adm_super_secret_test_token_0123456789abcdef";

function createTestD1() {
  const sqlite = new DatabaseSync(":memory:");
  sqlite.exec(SCHEMA_SQL);
  return {
    prepare(sql) {
      let params = [];
      const stmt = {
        bind(...values) {
          params = values;
          return stmt;
        },
        async run() {
          const info = sqlite.prepare(sql).run(...params);
          return { meta: { changes: Number(info.changes) } };
        },
        async first() {
          const row = sqlite.prepare(sql).get(...params);
          return row ?? null;
        },
        async all() {
          return { results: sqlite.prepare(sql).all(...params) };
        },
      };
      return stmt;
    },
  };
}

function createEnv(overrides = {}) {
  return {
    ADMIN_TOKEN,
    DB: createTestD1(),
    ASSETS: {
      async fetch(req) {
        const url = new URL(req.url);
        if (url.pathname === "/sw.js") {
          return new Response("// sw", {
            status: 200,
            headers: { "Content-Type": "text/javascript" },
          });
        }
        return new Response("<!doctype html><title>ok</title>", {
          status: 200,
          headers: { "Content-Type": "text/html; charset=utf-8" },
        });
      },
    },
    ...overrides,
  };
}

function req(path, { method = "GET", token = null, body = undefined, contentType = "application/json" } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = contentType;
  return new Request(`https://relay.example.com${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
  });
}

describe("Crossby usage relay", () => {
  it("serves health without authentication", async () => {
    const env = createEnv();
    const res = await handleRequest(req("/health"), env);
    assert.equal(res.status, 200);
    assert.deepEqual(await res.json(), { ok: true });
    assert.equal(res.headers.get("Cache-Control"), "no-store");
  });

  it("fails closed when ADMIN_TOKEN is missing or too short", async () => {
    const env = createEnv({ ADMIN_TOKEN: "short" });
    const res = await handleRequest(
      req("/v1/usage", { method: "PUT", token: "short", body: { readings: [] } }),
      env
    );
    assert.equal(res.status, 500);
  });

  it("rejects unauthorized writes, device listing, and missing-token reads", async () => {
    const env = createEnv();
    assert.equal((await handleRequest(req("/v1/usage"), env)).status, 401);
    assert.equal((await handleRequest(req("/v1/devices"), env)).status, 401);
    assert.equal(
      (await handleRequest(req("/v1/usage", { method: "PUT", token: "wrong_token_123456789", body: { readings: [] } }), env)).status,
      401
    );
    assert.equal(
      (await handleRequest(req("/v1/pair", { method: "POST" }), env)).status,
      401
    );
  });

  it("sanitizes uploaded usage snapshots and drops account_key/unknown fields", async () => {
    const env = createEnv();
    const payload = {
      fetched_at: "2026-12-24T12:00:00Z",
      secret_extra: "must-drop",
      readings: [
        {
          tool: "claude",
          source: "claude get_usage",
          status: "available",
          observed_at: "2026-12-24T12:00:00Z",
          plan: "Claude Pro",
          account_key: "deadbeef_secret_account_key",
          windows: [
            {
              name: "Current session",
              period: "5 hours",
              used_percent: 75.0,
              used: "12.50",
              limit: 100,
              unit: "usd",
              unlimited: false,
              resets_at: "2026-12-24T14:20:00Z",
              extra_leak: "nope",
            },
          ],
          paid_usage: [{ source: "Overage", used_cents: 0, mode: "unlimited", leak: 1 }],
        },
      ],
    };

    const putRes = await handleRequest(
      req("/v1/usage", { method: "PUT", token: ADMIN_TOKEN, body: payload }),
      env
    );
    assert.equal(putRes.status, 200);
    const putBody = await putRes.json();
    assert.equal(putBody.tool_count, 1);

    const getRes = await handleRequest(req("/v1/usage", { token: ADMIN_TOKEN }), env);
    assert.equal(getRes.status, 200);
    const data = await getRes.json();
    assert.equal(data.secret_extra, undefined);
    assert.equal(data.readings[0].account_key, undefined);
    assert.equal(data.readings[0].windows[0].extra_leak, undefined);
    assert.equal(data.readings[0].paid_usage[0].leak, undefined);
    assert.equal(data.readings[0].windows[0].used_percent, 75);
    assert.equal(data.readings[0].windows[0].used, "12.50");
    assert.equal(data.tool_order, null);
  });

  it("sanitizes and returns optional tool_order", async () => {
    const env = createEnv();
    const putRes = await handleRequest(
      req("/v1/usage", {
        method: "PUT",
        token: ADMIN_TOKEN,
        body: {
          fetched_at: "2026-12-26T12:00:00Z",
          tool_order: ["codex", "claude", "codex", "  ", 123, "grok"],
          readings: [{ tool: "claude", status: "available", windows: [] }],
        },
      }),
      env
    );
    assert.equal(putRes.status, 200);
    const data = await (await handleRequest(req("/v1/usage", { token: ADMIN_TOKEN }), env)).json();
    assert.deepEqual(data.tool_order, ["codex", "claude", "grok"]);
  });

  it("enforces content-type and max payload size", async () => {
    const env = createEnv();
    const wrongType = await handleRequest(
      req("/v1/usage", { method: "PUT", token: ADMIN_TOKEN, body: "{}", contentType: "text/plain" }),
      env
    );
    assert.equal(wrongType.status, 415);

    const tooBig = await handleRequest(
      req("/v1/usage", {
        method: "PUT",
        token: ADMIN_TOKEN,
        body: JSON.stringify({ readings: [{ tool: "x", source: "a".repeat(140_000) }] }),
      }),
      env
    );
    assert.equal(tooBig.status, 413);
  });

  it("pairs a device once via URL fragment code, isolates scopes, and revokes immediately", async () => {
    const env = createEnv();
    await handleRequest(
      req("/v1/usage", {
        method: "PUT",
        token: ADMIN_TOKEN,
        body: { fetched_at: "2026-12-24T12:00:00Z", readings: [{ tool: "codex", status: "available", windows: [] }] },
      }),
      env
    );

    const pairRes = await handleRequest(
      req("/v1/pair", { method: "POST", token: ADMIN_TOKEN, body: { label: "iPhone" } }),
      env
    );
    assert.equal(pairRes.status, 201);
    const pairData = await pairRes.json();
    assert.match(pairData.pair_path, /^\/#pair=[A-Za-z0-9_-]{32,}$/);
    assert.equal(pairData.pair_url, `https://relay.example.com${pairData.pair_path}`);

    // Concurrent claims: only one succeeds.
    const [claimA, claimB] = await Promise.all([
      handleRequest(req("/v1/pair/claim", { method: "POST", body: { code: pairData.code, label: "My iPhone" } }), env),
      handleRequest(req("/v1/pair/claim", { method: "POST", body: { code: pairData.code, label: "Replay" } }), env),
    ]);
    const statuses = [claimA.status, claimB.status].sort();
    assert.deepEqual(statuses, [201, 401]);
    const winner = claimA.status === 201 ? await claimA.json() : await claimB.json();
    assert.match(winner.token, /^dvc_/);

    // Paired device can read /v1/usage.
    const usageRes = await handleRequest(req("/v1/usage", { token: winner.token }), env);
    assert.equal(usageRes.status, 200);
    const usageBody = await usageRes.json();
    assert.equal(usageBody.device.label, "My iPhone");
    assert.equal(usageBody.readings[0].tool, "codex");

    // Device token CANNOT push usage, list devices, create pairing codes, or delete devices.
    assert.equal(
      (await handleRequest(req("/v1/usage", { method: "PUT", token: winner.token, body: { readings: [] } }), env)).status,
      401
    );
    assert.equal((await handleRequest(req("/v1/devices", { token: winner.token }), env)).status, 401);
    assert.equal((await handleRequest(req("/v1/pair", { method: "POST", token: winner.token }), env)).status, 401);
    assert.equal(
      (await handleRequest(req(`/v1/devices/${winner.device_id}`, { method: "DELETE", token: winner.token }), env)).status,
      401
    );

    // Admin device list never leaks token hashes.
    const listRes = await handleRequest(req("/v1/devices", { token: ADMIN_TOKEN }), env);
    assert.equal(listRes.status, 200);
    const listBody = await listRes.json();
    assert.equal(listBody.devices.length, 1);
    assert.equal(listBody.devices[0].id, winner.device_id);
    assert.equal(listBody.devices[0].token_hash, undefined);

    // Immediate revocation takes effect on the next request.
    const revokeRes = await handleRequest(
      req(`/v1/devices/${winner.device_id}`, { method: "DELETE", token: ADMIN_TOKEN }),
      env
    );
    assert.equal(revokeRes.status, 200);
    assert.equal((await handleRequest(req("/v1/usage", { token: winner.token }), env)).status, 401);
    assert.equal(
      (await handleRequest(req(`/v1/devices/${winner.device_id}`, { method: "DELETE", token: ADMIN_TOKEN }), env)).status,
      404
    );
  });

  it("lets a paired device disconnect itself via /v1/unpair", async () => {
    const env = createEnv();
    const pairData = await (
      await handleRequest(req("/v1/pair", { method: "POST", token: ADMIN_TOKEN }), env)
    ).json();
    const claim = await (
      await handleRequest(req("/v1/pair/claim", { method: "POST", body: { code: pairData.code, label: "Pixel" } }), env)
    ).json();

    assert.equal((await handleRequest(req("/v1/unpair", { method: "POST", token: claim.token }), env)).status, 200);
    assert.equal((await handleRequest(req("/v1/usage", { token: claim.token }), env)).status, 401);
  });

  it("applies strict security headers to static PWA assets", async () => {
    const env = createEnv();
    const page = await handleRequest(req("/"), env);
    assert.equal(page.status, 200);
    assert.match(page.headers.get("Content-Security-Policy"), /script-src 'self'/);
    assert.match(page.headers.get("Content-Security-Policy"), /style-src 'self'/);
    assert.match(page.headers.get("Content-Security-Policy"), /frame-ancestors 'none'/);
    assert.equal(page.headers.get("Referrer-Policy"), "no-referrer");
    assert.equal(page.headers.get("X-Content-Type-Options"), "nosniff");
    assert.ok(page.headers.get("Strict-Transport-Security"));

    const sw = await handleRequest(req("/sw.js"), env);
    assert.equal(sw.headers.get("Cache-Control"), "no-cache");
  });
});
