import {
  checkAdminToken,
  isValidPairingCode,
  parseBearerToken,
  randomToken,
  sha256Hex,
} from "./auth.js";
import { D1RelayStore } from "./store.js";
import {
  MAX_CONTROL_BODY_BYTES,
  MAX_USAGE_BODY_BYTES,
  isValidDeviceId,
  readBoundedJSON,
  sanitizeLabel,
  sanitizeUsagePayload,
} from "./validate.js";

const PAIRING_TTL_MS = 5 * 60 * 1000;

const APP_CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "connect-src 'self'",
  "manifest-src 'self'",
  "worker-src 'self'",
  "frame-ancestors 'none'",
  "base-uri 'none'",
  "form-action 'self'",
].join("; ");

function jsonResponse(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    },
  });
}

function withAssetSecurityHeaders(response, requestUrl) {
  const headers = new Headers(response.headers);
  headers.set("Content-Security-Policy", APP_CSP);
  headers.set("X-Content-Type-Options", "nosniff");
  headers.set("Referrer-Policy", "no-referrer");
  headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
  if (requestUrl.protocol === "https:") {
    headers.set("Strict-Transport-Security", "max-age=31536000; includeSubDomains");
  }
  if (requestUrl.pathname === "/sw.js") {
    headers.set("Cache-Control", "no-cache");
  }
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

async function requireAdmin(request, env) {
  const token = parseBearerToken(request);
  const check = await checkAdminToken(token, env.ADMIN_TOKEN);
  if (!check.configured) {
    return jsonResponse(500, { error: "Server ADMIN_TOKEN is not configured." });
  }
  if (!check.valid) {
    return jsonResponse(401, { error: "Unauthorized." });
  }
  return null;
}

async function authenticateReader(request, env, store) {
  const token = parseBearerToken(request);
  if (!token) {
    return { error: jsonResponse(401, { error: "Unauthorized." }) };
  }
  const adminCheck = await checkAdminToken(token, env.ADMIN_TOKEN);
  if (adminCheck.configured && adminCheck.valid) {
    return { role: "admin", device: null };
  }
  const tokenHash = await sha256Hex(token);
  const device = await store.findDeviceByTokenHash(tokenHash);
  if (!device) {
    return { error: jsonResponse(401, { error: "Unauthorized." }) };
  }
  return { role: "device", device };
}

export async function handleRequest(request, env, storeOverride = null) {
  const url = new URL(request.url);
  const { pathname } = url;
  const method = request.method.toUpperCase();

  if (pathname === "/health" && method === "GET") {
    return jsonResponse(200, { ok: true });
  }

  if (pathname.startsWith("/v1/")) {
    const store = storeOverride ?? new D1RelayStore(env.DB);

    if (pathname === "/v1/usage" && method === "PUT") {
      const authError = await requireAdmin(request, env);
      if (authError) {
        return authError;
      }
      const parsed = await readBoundedJSON(request, MAX_USAGE_BODY_BYTES);
      if (parsed.error) {
        return jsonResponse(parsed.status, { error: parsed.error });
      }
      const sanitized = sanitizeUsagePayload(parsed.value);
      if (sanitized.error) {
        return jsonResponse(400, { error: sanitized.error });
      }
      const receivedAt = new Date().toISOString();
      const fetchedAt = sanitized.payload.fetched_at ?? receivedAt;
      const storedPayload = {
        ...sanitized.payload,
        fetched_at: fetchedAt,
      };
      await store.putSnapshot({
        payload: storedPayload,
        fetchedAt,
        receivedAt,
      });
      return jsonResponse(200, {
        ok: true,
        fetched_at: fetchedAt,
        received_at: receivedAt,
        tool_count: storedPayload.readings.length,
      });
    }

    if (pathname === "/v1/usage" && method === "GET") {
      const auth = await authenticateReader(request, env, store);
      if (auth.error) {
        return auth.error;
      }
      const nowIso = new Date().toISOString();
      if (auth.device) {
        await store.touchDeviceLastSeen(auth.device.id, auth.device.last_seen_at, nowIso);
      }
      const snapshot = await store.getSnapshot();
      if (!snapshot) {
        return jsonResponse(404, { error: "No usage snapshot has been uploaded yet." });
      }
      return jsonResponse(200, {
        fetched_at: snapshot.fetched_at,
        received_at: snapshot.received_at,
        readings: snapshot.payload.readings,
        tool_order: Array.isArray(snapshot.payload.tool_order) ? snapshot.payload.tool_order : null,
        device: auth.device
          ? { id: auth.device.id, label: auth.device.label }
          : null,
      });
    }

    if (pathname === "/v1/pair" && method === "POST") {
      const authError = await requireAdmin(request, env);
      if (authError) {
        return authError;
      }
      let labelHint = null;
      const contentType = request.headers.get("Content-Type") ?? "";
      if (contentType.toLowerCase().includes("application/json")) {
        const parsed = await readBoundedJSON(request, MAX_CONTROL_BODY_BYTES);
        if (parsed.error) {
          return jsonResponse(parsed.status, { error: parsed.error });
        }
        if (parsed.value && typeof parsed.value === "object" && !Array.isArray(parsed.value)) {
          labelHint = parsed.value.label ? sanitizeLabel(parsed.value.label, "Phone") : null;
        }
      }
      const nowMs = Date.now();
      const expiresAtMs = nowMs + PAIRING_TTL_MS;
      const code = randomToken("", 24);
      const codeHash = await sha256Hex(code);
      await store.createPairingCode({
        codeHash,
        labelHint,
        createdAt: new Date(nowMs).toISOString(),
        expiresAtMs,
      });
      // Use a URL fragment so the pairing secret is never sent in logs or Referer headers.
      const pairPath = `/#pair=${code}`;
      return jsonResponse(201, {
        code,
        expires_at: new Date(expiresAtMs).toISOString(),
        pair_path: pairPath,
        pair_url: `${url.origin}${pairPath}`,
      });
    }

    if (pathname === "/v1/pair/claim" && method === "POST") {
      const parsed = await readBoundedJSON(request, MAX_CONTROL_BODY_BYTES);
      if (parsed.error) {
        return jsonResponse(parsed.status, { error: parsed.error });
      }
      const body = parsed.value;
      if (!body || typeof body !== "object" || Array.isArray(body)) {
        return jsonResponse(400, { error: "Payload must be a JSON object." });
      }
      const code = typeof body.code === "string" ? body.code.trim() : "";
      if (!isValidPairingCode(code)) {
        return jsonResponse(401, { error: "Invalid or expired pairing code." });
      }
      const codeHash = await sha256Hex(code);
      const consumed = await store.consumePairingCode(codeHash, Date.now());
      if (!consumed) {
        return jsonResponse(401, { error: "Invalid or expired pairing code." });
      }
      const deviceId = randomToken("dev_", 12);
      const deviceToken = randomToken("dvc_", 32);
      const tokenHash = await sha256Hex(deviceToken);
      const createdAt = new Date().toISOString();
      const label = sanitizeLabel(body.label, "Phone");
      await store.createDevice({
        id: deviceId,
        label,
        tokenHash,
        createdAt,
      });
      return jsonResponse(201, {
        device_id: deviceId,
        label,
        token: deviceToken,
        created_at: createdAt,
      });
    }

    if (pathname === "/v1/unpair" && method === "POST") {
      const token = parseBearerToken(request);
      if (!token) {
        return jsonResponse(401, { error: "Unauthorized." });
      }
      const tokenHash = await sha256Hex(token);
      const device = await store.findDeviceByTokenHash(tokenHash);
      if (!device) {
        return jsonResponse(401, { error: "Unauthorized." });
      }
      await store.deleteDevice(device.id);
      return jsonResponse(200, { ok: true });
    }

    if (pathname === "/v1/devices" && method === "GET") {
      const authError = await requireAdmin(request, env);
      if (authError) {
        return authError;
      }
      const devices = await store.listDevices();
      return jsonResponse(200, { devices });
    }

    if (pathname.startsWith("/v1/devices/") && method === "DELETE") {
      const authError = await requireAdmin(request, env);
      if (authError) {
        return authError;
      }
      const deviceId = pathname.slice("/v1/devices/".length);
      if (!isValidDeviceId(deviceId)) {
        return jsonResponse(400, { error: "Invalid device ID." });
      }
      const deleted = await store.deleteDevice(deviceId);
      if (!deleted) {
        return jsonResponse(404, { error: "Device not found." });
      }
      return jsonResponse(200, { ok: true });
    }

    return jsonResponse(404, { error: "Not found." });
  }

  if (method !== "GET" && method !== "HEAD") {
    return jsonResponse(405, { error: "Method not allowed." });
  }

  if (!env.ASSETS) {
    return jsonResponse(404, { error: "Not found." });
  }

  const assetResponse = await env.ASSETS.fetch(request);
  return withAssetSecurityHeaders(assetResponse, url);
}

export default {
  fetch(request, env) {
    return handleRequest(request, env);
  },
};
