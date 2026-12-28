export const MAX_USAGE_BODY_BYTES = 128 * 1024;
export const MAX_CONTROL_BODY_BYTES = 4 * 1024;

const ALLOWED_STATUSES = new Set([
  "available",
  "partial",
  "not_installed",
  "not_signed_in",
  "unsupported",
  "unavailable",
  "timed_out",
]);

const DECIMAL_STRING_PATTERN = /^[0-9]{1,40}(?:\.[0-9]{1,40})?$/;
const DEVICE_ID_PATTERN = /^[a-zA-Z0-9_-]{8,64}$/;
const CONTROL_CHARS_PATTERN = /[\u0000-\u001f\u007f]/g;

function cleanString(value, maxLen) {
  if (typeof value !== "string") {
    return null;
  }
  const cleaned = value.replace(CONTROL_CHARS_PATTERN, "").trim();
  if (!cleaned) {
    return null;
  }
  return cleaned.length > maxLen ? cleaned.slice(0, maxLen) : cleaned;
}

function cleanIso(value) {
  const str = cleanString(value, 64);
  if (!str) {
    return null;
  }
  const ms = Date.parse(str);
  return Number.isFinite(ms) ? str : null;
}

function cleanNonNegativeNumber(value) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    return null;
  }
  return value;
}

function cleanPositiveInt(value) {
  if (typeof value !== "number" || !Number.isInteger(value) || value <= 0) {
    return null;
  }
  return value;
}

function cleanAmount(value) {
  if (typeof value === "number") {
    return Number.isFinite(value) && value >= 0 ? value : null;
  }
  if (typeof value === "string" && DECIMAL_STRING_PATTERN.test(value)) {
    return value;
  }
  return null;
}

function sanitizeWindow(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const name = cleanString(raw.name, 120);
  if (!name) {
    return null;
  }
  const models = Array.isArray(raw.models)
    ? raw.models
        .slice(0, 64)
        .map((item) => cleanString(item, 120))
        .filter(Boolean)
    : [];
  return {
    name,
    period: cleanString(raw.period, 40),
    window_minutes: cleanPositiveInt(raw.window_minutes),
    used_percent: cleanNonNegativeNumber(raw.used_percent),
    used: cleanAmount(raw.used),
    limit: cleanAmount(raw.limit),
    unit: cleanString(raw.unit, 32),
    unlimited: raw.unlimited === true,
    resets_at: cleanIso(raw.resets_at),
    reset_label: cleanString(raw.reset_label, 160),
    pool_id: cleanString(raw.pool_id, 120),
    window_id: cleanString(raw.window_id, 120),
    models,
    plan: cleanString(raw.plan, 120),
  };
}

function sanitizeSpend(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const source = cleanString(raw.source, 160);
  const usedCents = raw.used_cents;
  if (!source || typeof usedCents !== "number" || !Number.isSafeInteger(usedCents) || usedCents < 0) {
    return null;
  }
  return {
    source,
    used_cents: usedCents,
    mode: cleanString(raw.mode, 64),
  };
}

function sanitizeReading(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const tool = cleanString(raw.tool, 64);
  if (!tool) {
    return null;
  }
  const status = typeof raw.status === "string" && ALLOWED_STATUSES.has(raw.status)
    ? raw.status
    : "unavailable";
  const windows = Array.isArray(raw.windows)
    ? raw.windows.slice(0, 64).map(sanitizeWindow).filter(Boolean)
    : [];
  const paidUsage = Array.isArray(raw.paid_usage)
    ? raw.paid_usage.slice(0, 32).map(sanitizeSpend).filter(Boolean)
    : [];
  // Intentionally allowlist only public display fields — account_key and unknown fields are dropped.
  return {
    tool,
    source: cleanString(raw.source, 200) ?? "",
    status,
    observed_at: cleanIso(raw.observed_at),
    plan: cleanString(raw.plan, 120),
    windows,
    paid_usage: paidUsage,
  };
}

export function sanitizeUsagePayload(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { error: "Payload must be a JSON object." };
  }
  if (!Array.isArray(raw.readings)) {
    return { error: "Payload must include a readings array." };
  }
  if (raw.readings.length > 50) {
    return { error: "Too many tool readings." };
  }
  const readings = raw.readings.map(sanitizeReading).filter(Boolean);
  if (readings.length !== raw.readings.length) {
    return { error: "One or more tool readings are invalid." };
  }
  let toolOrder = null;
  if (Array.isArray(raw.tool_order)) {
    const seen = new Set();
    const cleaned = [];
    for (const item of raw.tool_order.slice(0, 50)) {
      const id = cleanString(item, 64);
      if (id && !seen.has(id)) {
        seen.add(id);
        cleaned.push(id);
      }
    }
    toolOrder = cleaned;
  }
  return {
    payload: {
      fetched_at: cleanIso(raw.fetched_at),
      readings,
      tool_order: toolOrder,
    },
  };
}

export function sanitizeLabel(raw, fallback = "Device") {
  return cleanString(raw, 60) ?? fallback;
}

export function isValidDeviceId(id) {
  return typeof id === "string" && DEVICE_ID_PATTERN.test(id);
}

export async function readBoundedJSON(request, maxBytes) {
  const contentType = request.headers.get("Content-Type") ?? "";
  if (!contentType.toLowerCase().includes("application/json")) {
    return { status: 415, error: "Content-Type must be application/json." };
  }
  const lengthHeader = request.headers.get("Content-Length");
  if (lengthHeader) {
    const parsedLength = Number(lengthHeader);
    if (Number.isFinite(parsedLength) && parsedLength > maxBytes) {
      return { status: 413, error: "Request body is too large." };
    }
  }
  const reader = request.body?.getReader();
  if (!reader) {
    return { status: 400, error: "Request body is empty." };
  }
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel();
        return { status: 413, error: "Request body is too large." };
      }
      chunks.push(value);
    }
  } catch {
    return { status: 400, error: "Failed to read request body." };
  }
  if (total === 0) {
    return { status: 400, error: "Request body is empty." };
  }
  const combined = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }
  try {
    const text = new TextDecoder("utf-8", { fatal: true }).decode(combined);
    return { value: JSON.parse(text) };
  } catch {
    return { status: 400, error: "Invalid UTF-8 JSON body." };
  }
}
