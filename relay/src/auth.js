const BEARER_PATTERN = /^Bearer ([A-Za-z0-9_-]{16,256})$/;
const PAIRING_CODE_PATTERN = /^[A-Za-z0-9_-]{24,64}$/;
const encoder = new TextEncoder();

export async function sha256Hex(value) {
  const digest = await crypto.subtle.digest("SHA-256", encoder.encode(value));
  const bytes = new Uint8Array(digest);
  let hex = "";
  for (let i = 0; i < bytes.length; i += 1) {
    hex += bytes[i].toString(16).padStart(2, "0");
  }
  return hex;
}

export function timingSafeEqualHex(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) {
    return false;
  }
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export function randomToken(prefix = "", byteLength = 32) {
  const bytes = new Uint8Array(byteLength);
  crypto.getRandomValues(bytes);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  const encoded = btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  return `${prefix}${encoded}`;
}

export function parseBearerToken(request) {
  const header = request.headers.get("Authorization");
  if (!header) {
    return null;
  }
  const match = BEARER_PATTERN.exec(header.trim());
  return match ? match[1] : null;
}

export function isValidPairingCode(code) {
  return typeof code === "string" && PAIRING_CODE_PATTERN.test(code);
}

/**
 * Verify the configured ADMIN_TOKEN using SHA-256 + constant-time compare so
 * secret length and prefix do not leak through timing.
 */
export async function checkAdminToken(candidate, configuredAdminToken) {
  if (typeof configuredAdminToken !== "string" || configuredAdminToken.length < 16) {
    return { configured: false, valid: false };
  }
  if (!candidate) {
    return { configured: true, valid: false };
  }
  const [candidateHash, expectedHash] = await Promise.all([
    sha256Hex(candidate),
    sha256Hex(configuredAdminToken),
  ]);
  return {
    configured: true,
    valid: timingSafeEqualHex(candidateHash, expectedHash),
  };
}
