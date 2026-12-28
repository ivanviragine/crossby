(() => {
  "use strict";

  const STORAGE_TOKEN = "crossby_usage_device_token";
  const STORAGE_DEVICE = "crossby_usage_device_meta";
  const STORAGE_SNAPSHOT = "crossby_usage_last_snapshot";
  const STORAGE_ORDER = "crossby_usage_tool_order";
  const TOOL_ORDER = ["claude", "codex", "copilot", "antigravity-cli", "grok", "cursor"];
  const TOOL_NAMES = {
    claude: "Claude Code",
    codex: "Codex",
    copilot: "GitHub Copilot",
    "antigravity-cli": "Antigravity",
    grok: "Grok Build",
    cursor: "Cursor",
  };
  const TOOL_USAGE_URLS = {
    claude: "https://claude.ai/new#settings/usage",
    codex: "https://chatgpt.com/settings/usage?tab=overview",
    copilot: "https://github.com/settings/copilot/features",
    "antigravity-cli": "https://antigravity.google.com/remote?settingsOpen=true&settingsScreen=Usage",
    grok: "https://grok.com/dashboard/usage",
    cursor: "https://cursor.com/dashboard/usage",
  };
  const STATUS_LABELS = {
    available: "Available",
    partial: "No quota reading available",
    not_installed: "CLI not found",
    not_signed_in: "Sign-in required",
    unsupported: "Usage unavailable in this CLI",
    unavailable: "No quota reading available",
    timed_out: "Timed out",
  };
  const UNIT_LABELS = {
    ai_credits: "AI credits",
    credits: "credits",
    requests: "requests",
    usd: "USD",
  };
  const SVG_NS = "http://www.w3.org/2000/svg";
  const STALE_AFTER_MS = 15 * 60 * 1000;
  const REFRESH_INTERVAL_MS = 2 * 60 * 1000;

  const pairView = document.getElementById("pair-view");
  const pairForm = document.getElementById("pair-form");
  const pairNotice = document.getElementById("pair-notice");
  const deviceLabelInput = document.getElementById("device-label");
  const pairCodeInput = document.getElementById("pair-code");
  const pairSubmit = document.getElementById("pair-submit");

  const dashboardView = document.getElementById("dashboard-view");
  const freshnessText = document.getElementById("freshness-text");
  const statusBanner = document.getElementById("status-banner");
  const summaryStrip = document.getElementById("summary-strip");
  const cardsEl = document.getElementById("cards");
  const refreshBtn = document.getElementById("refresh-btn");
  const settingsBtn = document.getElementById("settings-btn");
  const settingsDrawer = document.getElementById("settings-drawer");
  const drawerClose = document.getElementById("drawer-close");
  const drawerDeviceInfo = document.getElementById("drawer-device-info");
  const orderListEl = document.getElementById("order-list");
  const orderResetBtn = document.getElementById("order-reset-btn");
  const unpairBtn = document.getElementById("unpair-btn");

  const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
  let snapshot = loadStoredJSON(STORAGE_SNAPSHOT);
  let deviceMeta = loadStoredJSON(STORAGE_DEVICE);
  let localOrder = loadStoredOrder();
  let isRefreshing = false;
  let activeUsageAbort = null;
  let authEpoch = 0;
  let refreshTimer = null;
  let tickTimer = null;
  let lastError = null;
  let gradCounter = 0;

  function loadStoredJSON(key) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  }

  function saveStoredJSON(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      // Ignore storage quota / private mode issues.
    }
  }

  function clearAuth() {
    authEpoch += 1;
    stopTimers();
    if (activeUsageAbort) {
      activeUsageAbort.abort();
      activeUsageAbort = null;
    }
    isRefreshing = false;
    refreshBtn.classList.remove("is-spinning");
    try {
      localStorage.removeItem(STORAGE_TOKEN);
      localStorage.removeItem(STORAGE_DEVICE);
      localStorage.removeItem(STORAGE_SNAPSHOT);
    } catch {
      // Ignore storage errors.
    }
    snapshot = null;
    deviceMeta = null;
    lastError = null;
  }

  function getToken() {
    try {
      return localStorage.getItem(STORAGE_TOKEN);
    } catch {
      return null;
    }
  }

  function defaultDeviceName() {
    const ua = navigator.userAgent || "";
    if (/iPhone/i.test(ua)) return "iPhone";
    if (/iPad/i.test(ua)) return "iPad";
    if (/Android/i.test(ua)) return "Android Phone";
    if (/Macintosh/i.test(ua)) return "Mac";
    return "Phone";
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs = {}) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs)) {
      node.setAttribute(key, String(value));
    }
    return node;
  }

  function createExternalLink(toolId) {
    const url = TOOL_USAGE_URLS[toolId];
    if (!url) return null;
    const name = TOOL_NAMES[toolId] || toolId;
    const link = document.createElement("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.className = "ext-link";
    link.setAttribute("aria-label", `Open ${name} usage page`);
    link.title = `Open ${name} usage page`;
    const svg = svgEl("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" });
    svg.appendChild(
      svgEl("path", {
        d: "M14 4h6v6M20 4l-9 9M10 6H6a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-4",
        fill: "none",
        stroke: "currentColor",
        "stroke-width": "2",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      })
    );
    link.appendChild(svg);
    return link;
  }

  function createToolIcon(toolId, small = false) {
    const dark = darkQuery.matches;
    const svg = svgEl("svg", {
      viewBox: "0 0 16 16",
      class: small ? "tool-icon-sm" : "tool-icon",
      "aria-hidden": "true",
    });

    if (toolId === "claude") {
      const color = dark ? "#F08C6A" : "#D96643";
      const coords = [
        [8, 1.8, 8, 14.2],
        [1.8, 8, 14.2, 8],
        [3.5, 3.5, 12.5, 12.5],
        [12.5, 3.5, 3.5, 12.5],
      ];
      for (const [x1, y1, x2, y2] of coords) {
        svg.appendChild(
          svgEl("line", { x1, y1, x2, y2, stroke: color, "stroke-width": "1.85", "stroke-linecap": "round" })
        );
      }
      svg.appendChild(svgEl("circle", { cx: 8, cy: 8, r: 2.1, fill: color }));
    } else if (toolId === "codex") {
      const stroke = dark ? "#34D399" : "#059669";
      for (let i = 0; i < 6; i += 1) {
        const g = svgEl("g", { transform: `translate(8 8) rotate(${i * 60})` });
        g.appendChild(
          svgEl("rect", {
            x: -1.1,
            y: -6.3,
            width: 4.5,
            height: 8.6,
            rx: 2.25,
            fill: "none",
            stroke,
            "stroke-width": "1.25",
          })
        );
        svg.appendChild(g);
      }
    } else if (toolId === "copilot") {
      const bg = dark ? "#8B5CF6" : "#6D28D9";
      svg.appendChild(svgEl("rect", { x: 0.8, y: 3, width: 14.4, height: 10, rx: 4.8, fill: bg }));
      svg.appendChild(svgEl("rect", { x: 2.5, y: 4.9, width: 11, height: 6.2, rx: 3.1, fill: "#1E1B4B", "fill-opacity": "0.36" }));
      svg.appendChild(svgEl("rect", { x: 4.5, y: 6.3, width: 2.3, height: 3.5, rx: 1.15, fill: "#FFFFFF" }));
      svg.appendChild(svgEl("rect", { x: 9.2, y: 6.3, width: 2.3, height: 3.5, rx: 1.15, fill: "#FFFFFF" }));
    } else if (toolId === "antigravity-cli") {
      const gid = `agy-g-${++gradCounter}`;
      const defs = svgEl("defs");
      const grad = svgEl("linearGradient", { id: gid, x1: "0%", y1: "0%", x2: "100%", y2: "100%" });
      grad.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#3B82F6" }));
      grad.appendChild(svgEl("stop", { offset: "55%", "stop-color": "#6366F1" }));
      grad.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#EC4899" }));
      defs.appendChild(grad);
      svg.appendChild(defs);
      svg.appendChild(
        svgEl("path", {
          d: "M8 0.8 C8.7 5.2 10.8 7.3 15.2 8 C10.8 8.7 8.7 10.8 8 15.2 C7.3 10.8 5.2 8.7 0.8 8 C5.2 7.3 7.3 5.2 8 0.8 Z",
          fill: `url(#${gid})`,
        })
      );
    } else if (toolId === "grok") {
      const bg = dark ? "#F8FAFC" : "#111827";
      const fg = dark ? "#0F172A" : "#FFFFFF";
      svg.appendChild(svgEl("circle", { cx: 8, cy: 8, r: 6.8, fill: bg }));
      svg.appendChild(svgEl("circle", { cx: 8, cy: 8, r: 3.6, fill: "none", stroke: fg, "stroke-width": "1.6" }));
      svg.appendChild(svgEl("line", { x1: 4, y1: 12.2, x2: 12.2, y2: 3.8, stroke: fg, "stroke-width": "1.85", "stroke-linecap": "round" }));
    } else {
      const top = dark ? "#38BDF8" : "#0284C7";
      const left = dark ? "#94A3B8" : "#1E293B";
      const right = dark ? "#E2E8F0" : "#475569";
      svg.appendChild(svgEl("polygon", { points: "8,1.2 14.2,4.7 8,8.2 1.8,4.7", fill: top }));
      svg.appendChild(svgEl("polygon", { points: "1.8,4.7 8,8.2 8,14.8 1.8,11.3", fill: left }));
      svg.appendChild(svgEl("polygon", { points: "14.2,4.7 8,8.2 8,14.8 14.2,11.3", fill: right }));
    }
    return svg;
  }

  function brandColorsForBar(toolId, percent, dark) {
    if (percent !== null && percent > 95) {
      return dark ? ["#EF4444", "#FCA5A5"] : ["#DC2626", "#F87171"];
    }
    if (percent !== null && percent > 90) {
      return dark ? ["#F97316", "#FDBA74"] : ["#EA580C", "#FB923C"];
    }
    if (percent !== null && percent > 80) {
      return dark ? ["#F59E0B", "#FDE68A"] : ["#D97706", "#F59E0B"];
    }
    if (toolId === "antigravity-cli") {
      return ["#3B82F6", "#6366F1", "#EC4899"];
    }
    switch (toolId) {
      case "claude": return dark ? ["#F08C6A", "#F5A88D"] : ["#D96643", "#E48163"];
      case "codex": return dark ? ["#34D399", "#6EE7B7"] : ["#059669", "#10B981"];
      case "copilot": return dark ? ["#A78BFA", "#C4B5FD"] : ["#6D28D9", "#8B5CF6"];
      case "grok": return dark ? ["#E2E8F0", "#F8FAFC"] : ["#111827", "#334155"];
      default: return dark ? ["#38BDF8", "#7DD3FC"] : ["#0284C7", "#38BDF8"];
    }
  }

  function createProgressBar(toolId, percent) {
    const dark = darkQuery.matches;
    const svg = svgEl("svg", {
      viewBox: "0 0 100 7",
      preserveAspectRatio: "none",
      class: "bar-svg",
      "aria-hidden": "true",
    });
    const gid = `bar-g-${++gradCounter}`;
    const colors = brandColorsForBar(toolId, percent, dark);
    const defs = svgEl("defs");
    const grad = svgEl("linearGradient", { id: gid, x1: "0%", y1: "0%", x2: "100%", y2: "0%" });
    colors.forEach((color, idx) => {
      const offset = colors.length === 1 ? 0 : Math.round((idx / (colors.length - 1)) * 100);
      grad.appendChild(svgEl("stop", { offset: `${offset}%`, "stop-color": color }));
    });
    defs.appendChild(grad);
    svg.appendChild(defs);
    svg.appendChild(
      svgEl("rect", {
        x: 0,
        y: 0,
        width: 100,
        height: 7,
        rx: 3.5,
        fill: dark ? "rgba(255,255,255,0.11)" : "rgba(15,23,42,0.09)",
      })
    );
    if (percent !== null && percent > 0) {
      const clamped = Math.max(2, Math.min(100, percent));
      svg.appendChild(
        svgEl("rect", {
          x: 0,
          y: 0,
          width: clamped.toFixed(2),
          height: 7,
          rx: 3.5,
          fill: `url(#${gid})`,
        })
      );
    }
    return svg;
  }

  function effectivePercent(win) {
    if (typeof win.used_percent === "number" && Number.isFinite(win.used_percent)) {
      return win.used_percent;
    }
    if (
      win.used === null || win.used === undefined || win.used === "" ||
      win.limit === null || win.limit === undefined || win.limit === ""
    ) {
      return null;
    }
    const used = Number(win.used);
    const limit = Number(win.limit);
    if (Number.isFinite(used) && Number.isFinite(limit) && limit > 0) {
      return (used / limit) * 100;
    }
    return null;
  }

  function periodShort(win) {
    if (typeof win.window_minutes === "number" && win.window_minutes > 0) {
      if (win.window_minutes % 1440 === 0) return `${win.window_minutes / 1440}d`;
      if (win.window_minutes % 60 === 0) return `${win.window_minutes / 60}h`;
      return `${win.window_minutes}m`;
    }
    if (!win.period) return "";
    const p = win.period.toLowerCase();
    if (p === "5 hours" || p === "5h") return "5h";
    if (p === "7 days" || p === "weekly") return "7d";
    if (p === "monthly") return "mo";
    return p;
  }

  function sharedPlanFor(reading) {
    const plans = [];
    if (reading.plan) plans.push(reading.plan);
    for (const win of reading.windows || []) {
      if (win.plan && !plans.includes(win.plan)) plans.push(win.plan);
    }
    return plans.length === 1 ? plans[0] : null;
  }

  function displayWindowLabel(win, toolId, sharedPlan) {
    const name = win.name || "Quota";
    const lower = name.toLowerCase();
    if (lower.startsWith("current session")) return "Session";
    if (lower.startsWith("current week")) {
      return lower.includes("all models") ? "Week" : name.replace("Current week ", "");
    }
    if (lower === "claude and gpt models") return "Claude / GPT";
    if (lower === "gemini models") return "Gemini";
    if (lower === "codex" || (toolId === "grok" && sharedPlan && lower === sharedPlan.toLowerCase())) {
      return "Included";
    }
    if (toolId === "copilot") return name.charAt(0).toUpperCase() + name.slice(1);
    return name;
  }

  function formatAmount(raw) {
    const num = Number(raw);
    if (!Number.isFinite(num)) return String(raw);
    return new Intl.NumberFormat("en-US", { maximumFractionDigits: Number.isInteger(num) ? 0 : 2 }).format(num);
  }

  function formatPercent(val) {
    if (val >= 99.95 || val === Math.round(val)) return `${Math.round(val)}%`;
    if (val < 10) return `${val.toFixed(1)}%`;
    return `${Math.round(val)}%`;
  }

  function formatAge(iso, nowMs) {
    if (!iso) return "unknown time";
    const ms = Date.parse(iso);
    if (!Number.isFinite(ms)) return "unknown time";
    const secs = Math.max(0, Math.floor((nowMs - ms) / 1000));
    if (secs < 60) return "just now";
    const mins = Math.floor(secs / 60);
    if (mins < 60) return `${mins}m ago`;
    const hours = Math.floor(mins / 60);
    const remMins = mins % 60;
    if (hours < 24) return remMins > 0 ? `${hours}h ${remMins}m ago` : `${hours}h ago`;
    return `${Math.floor(hours / 24)}d ago`;
  }

  function resetHorizonClass(win, nowMs) {
    if (!win.resets_at) return "";
    const targetMs = Date.parse(win.resets_at);
    if (!Number.isFinite(targetMs)) return "";
    const secs = (targetMs - nowMs) / 1000;
    if (secs <= 3600) return "reset-imminent";
    if (secs <= 6 * 3600) return "reset-today";
    if (secs <= 48 * 3600) return "reset-mid";
    if (secs <= 5 * 24 * 3600) return "reset-far";
    return "reset-very-far";
  }

  function formatReset(win, nowMs) {
    if (win.resets_at) {
      const targetMs = Date.parse(win.resets_at);
      if (Number.isFinite(targetMs)) {
        const diff = targetMs - nowMs;
        if (diff <= 0) return "resetting";
        const totalMins = Math.floor(diff / 60000);
        if (totalMins < 1) return "<1m";
        const totalHours = Math.floor(totalMins / 60);
        const mins = totalMins % 60;
        const days = Math.floor(totalHours / 24);
        const hours = totalHours % 24;
        if (days > 0) return hours > 0 ? `in ${days}d ${hours}h` : `in ${days}d`;
        if (totalHours > 0) return mins > 0 ? `in ${totalHours}h ${mins}m` : `in ${totalHours}h`;
        return `in ${mins}m`;
      }
    }
    return win.reset_label || "";
  }

  function loadStoredOrder() {
    const raw = loadStoredJSON(STORAGE_ORDER);
    return Array.isArray(raw) && raw.every((item) => typeof item === "string") ? raw : null;
  }

  function effectiveOrder() {
    const source = localOrder || (Array.isArray(snapshot?.tool_order) ? snapshot.tool_order : null) || TOOL_ORDER;
    const result = [];
    const seen = new Set();
    for (const id of [...source, ...TOOL_ORDER, ...(snapshot?.readings || []).map((r) => r.tool)]) {
      if (typeof id === "string" && id && !seen.has(id)) {
        seen.add(id);
        result.push(id);
      }
    }
    return result;
  }

  function moveToolOrder(toolId, delta) {
    const order = effectiveOrder();
    const idx = order.indexOf(toolId);
    const target = idx + delta;
    if (idx === -1 || target < 0 || target >= order.length) return;
    [order[idx], order[target]] = [order[target], order[idx]];
    localOrder = order;
    saveStoredJSON(STORAGE_ORDER, order);
    renderDashboard();
  }

  function renderOrderList() {
    const order = effectiveOrder();
    orderResetBtn.textContent = localOrder ? "Use Mac order" : "Synced";
    orderResetBtn.disabled = !localOrder;
    orderListEl.replaceChildren();
    order.forEach((toolId, idx) => {
      const row = el("div", "order-row");
      const left = el("div", "order-left");
      left.appendChild(createToolIcon(toolId, true));
      left.appendChild(el("span", "", TOOL_NAMES[toolId] || toolId));
      row.appendChild(left);

      const actions = el("div", "order-actions");
      const up = el("button", "order-btn", "↑");
      up.type = "button";
      up.disabled = idx === 0;
      up.setAttribute("aria-label", `Move ${TOOL_NAMES[toolId] || toolId} up`);
      up.addEventListener("click", () => moveToolOrder(toolId, -1));

      const down = el("button", "order-btn", "↓");
      down.type = "button";
      down.disabled = idx === order.length - 1;
      down.setAttribute("aria-label", `Move ${TOOL_NAMES[toolId] || toolId} down`);
      down.addEventListener("click", () => moveToolOrder(toolId, 1));

      actions.appendChild(up);
      actions.appendChild(down);
      row.appendChild(actions);
      orderListEl.appendChild(row);
    });
  }

  function sortedReadings(readings) {
    const order = effectiveOrder();
    return [...(readings || [])].sort((a, b) => {
      const ai = order.indexOf(a.tool);
      const bi = order.indexOf(b.tool);
      const ao = ai === -1 ? order.length : ai;
      const bo = bi === -1 ? order.length : bi;
      return ao !== bo ? ao - bo : String(a.tool).localeCompare(String(b.tool));
    });
  }

  function isShortWindow(win) {
    if (typeof win.window_minutes === "number" && win.window_minutes > 0) {
      return win.window_minutes <= 1440;
    }
    const p = (win.period || "").toLowerCase();
    if (p === "5 hours" || p === "5h" || p === "session" || p === "daily") return true;
    return (win.name || "").toLowerCase().includes("session");
  }

  function isOverallWindow(win) {
    if (typeof win.window_minutes === "number" && win.window_minutes > 0) {
      return win.window_minutes > 1440;
    }
    const p = (win.period || "").toLowerCase();
    if (p === "7 days" || p === "weekly" || p === "monthly") return true;
    const n = (win.name || "").toLowerCase();
    return n.includes("week") || n.includes("month");
  }

  function summaryItemFor(reading) {
    const groups = new Map();
    for (const win of reading.windows || []) {
      if (win.unlimited) continue;
      const pct = effectivePercent(win);
      if (pct === null) continue;
      const key = win.pool_id || "__default__";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push({ win, pct });
    }
    if (groups.size === 0) return null;

    let best = null;
    let bestScore = [-1, -1];
    for (const entries of groups.values()) {
      const maxAll = Math.max(...entries.map((e) => e.pct));
      const shortEntries = entries.filter((e) => isShortWindow(e.win));
      const maxShort = shortEntries.length ? Math.max(...shortEntries.map((e) => e.pct)) : -1;
      if (maxAll > bestScore[0] || (maxAll === bestScore[0] && maxShort > bestScore[1])) {
        best = entries;
        bestScore = [maxAll, maxShort];
      }
    }
    const shortEntries = best.filter((e) => isShortWindow(e.win));
    const overallEntries = best.filter((e) => isOverallWindow(e.win));
    if (shortEntries.length && overallEntries.length) {
      return {
        primary: Math.max(...shortEntries.map((e) => e.pct)),
        secondary: Math.max(...overallEntries.map((e) => e.pct)),
      };
    }
    return {
      primary: Math.max(...best.map((e) => e.pct)),
      secondary: null,
    };
  }

  function warnClass(pct) {
    if (pct === null) return "";
    if (pct > 95) return "pct-warn-95";
    if (pct > 90) return "pct-warn-90";
    if (pct > 80) return "pct-warn-80";
    return "";
  }

  function pctClass(pct) {
    if (pct === null) return "";
    if (pct > 95) return "pct-warn-95";
    if (pct > 90) return "pct-warn-90";
    if (pct > 80) return "pct-warn-80";
    if (pct < 50) return "pct-ok";
    return "";
  }

  function showPairScreen(noticeText = "") {
    stopTimers();
    dashboardView.hidden = true;
    pairView.hidden = false;
    settingsDrawer.hidden = true;
    if (!deviceLabelInput.value) {
      deviceLabelInput.value = defaultDeviceName();
    }
    if (noticeText) {
      pairNotice.textContent = noticeText;
      pairNotice.hidden = false;
    } else {
      pairNotice.hidden = true;
      pairNotice.textContent = "";
    }
  }

  function renderDashboard() {
    const nowMs = Date.now();
    pairView.hidden = true;
    dashboardView.hidden = false;

    const fetchedAt = snapshot?.fetched_at || null;
    const fetchedMs = fetchedAt ? Date.parse(fetchedAt) : NaN;
    const isStale = Number.isFinite(fetchedMs) && nowMs - fetchedMs > STALE_AFTER_MS;

    if (isRefreshing && !snapshot) {
      freshnessText.textContent = "Loading quotas…";
      freshnessText.className = "subtitle";
    } else if (fetchedAt) {
      const age = formatAge(fetchedAt, nowMs);
      freshnessText.textContent = isStale ? `Mac may be asleep · ${age}` : `Updated ${age}`;
      freshnessText.className = isStale ? "subtitle is-stale" : "subtitle";
    } else {
      freshnessText.textContent = "Waiting for Mac to push data…";
      freshnessText.className = "subtitle";
    }

    if (lastError) {
      statusBanner.textContent = snapshot ? `Offline or unreachable (${lastError}) · showing saved snapshot.` : lastError;
      statusBanner.hidden = false;
    } else {
      statusBanner.hidden = true;
      statusBanner.textContent = "";
    }

    drawerDeviceInfo.textContent = deviceMeta?.label
      ? `Connected as “${deviceMeta.label}”. Disconnecting revokes this device's access token immediately.`
      : "Disconnecting revokes this device's access token immediately.";
    renderOrderList();

    const readings = sortedReadings(snapshot?.readings || []);
    const active = readings.filter((r) => (r.windows?.length || 0) > 0 || (r.paid_usage?.length || 0) > 0);
    const inactive = readings.filter((r) => (r.windows?.length || 0) === 0 && (r.paid_usage?.length || 0) === 0);

    summaryStrip.replaceChildren();
    let pillCount = 0;
    for (const reading of active) {
      const summary = summaryItemFor(reading);
      if (!summary) continue;
      pillCount += 1;
      const pill = el("span", "summary-pill");
      pill.appendChild(createToolIcon(reading.tool, true));
      const valueWrap = el("span", "summary-value");
      if (summary.secondary !== null) {
        valueWrap.appendChild(el("span", warnClass(summary.primary), `${Math.round(summary.primary)}`));
        valueWrap.appendChild(el("span", "summary-sep", "/"));
        valueWrap.appendChild(el("span", warnClass(summary.secondary), `${Math.round(summary.secondary)}%`));
      } else {
        valueWrap.appendChild(el("span", warnClass(summary.primary), `${Math.round(summary.primary)}%`));
      }
      pill.appendChild(valueWrap);
      summaryStrip.appendChild(pill);
    }
    summaryStrip.hidden = pillCount === 0;

    cardsEl.replaceChildren();
    if (active.length === 0 && inactive.length === 0) {
      cardsEl.appendChild(el("div", "card empty", isRefreshing ? "Fetching latest usage…" : "No usage snapshot uploaded yet."));
      return;
    }

    for (const reading of active) {
      const card = el("section", "card");
      const header = el("div", "card-header");
      header.appendChild(createToolIcon(reading.tool));
      header.appendChild(el("span", "card-title", TOOL_NAMES[reading.tool] || reading.tool));
      const plan = sharedPlanFor(reading);
      if (plan) {
        header.appendChild(el("span", `plan-badge plan-${reading.tool}`, plan));
      }
      const extLink = createExternalLink(reading.tool);
      if (extLink) {
        extLink.classList.add("ext-link-push");
        header.appendChild(extLink);
      }
      card.appendChild(header);

      if (reading.windows?.length) {
        const list = el("div", "windows");
        for (const win of reading.windows) {
          const row = el("div");
          const top = el("div", "window-top");
          const labelGroup = el("div", "window-label-group");
          labelGroup.appendChild(el("span", "window-label", displayWindowLabel(win, reading.tool, plan)));
          const period = periodShort(win);
          if (period) {
            labelGroup.appendChild(el("span", "period-chip", period));
          }
          top.appendChild(labelGroup);

          const pct = effectivePercent(win);
          if (win.unlimited) {
            top.appendChild(el("span", "window-pct pct-ok", "Unlimited"));
          } else if (pct !== null) {
            top.appendChild(el("span", `window-pct ${pctClass(pct)}`, formatPercent(pct)));
          } else {
            top.appendChild(el("span", "window-pct", "—"));
          }
          row.appendChild(top);

          if (!win.unlimited) {
            row.appendChild(createProgressBar(reading.tool, pct));
          }

          const unit = UNIT_LABELS[win.unit] || win.unit || "";
          const detail = win.used !== null && win.used !== undefined
            ? (win.limit !== null && win.limit !== undefined
                ? `${formatAmount(win.used)} / ${formatAmount(win.limit)}${unit ? ` ${unit}` : ""}`
                : `${formatAmount(win.used)}${unit ? ` ${unit}` : ""} used`)
            : "";
          const reset = formatReset(win, nowMs);
          if (detail || reset) {
            const meta = el("div", "window-meta");
            meta.appendChild(el("span", "", detail));
            const rClass = resetHorizonClass(win, nowMs);
            meta.appendChild(el("span", rClass ? `reset-label ${rClass}` : "", reset ? `↻ ${reset}` : ""));
            row.appendChild(meta);
          }
          list.appendChild(row);
        }
        card.appendChild(list);
      }

      for (const spend of reading.paid_usage || []) {
        const cents = Number(spend.used_cents) || 0;
        const paidRow = el("div", cents > 0 ? "paid-row is-nonzero" : "paid-row");
        paidRow.appendChild(el("span", "", spend.source || "Paid usage"));
        const modeSuffix = spend.mode ? ` · ${spend.mode}` : "";
        paidRow.appendChild(el("span", "", `$${(cents / 100).toFixed(2)}${modeSuffix}`));
        card.appendChild(paidRow);
      }

      cardsEl.appendChild(card);
    }

    if (inactive.length > 0) {
      const card = el("section", "card");
      card.appendChild(el("div", "section-label", "OTHER TOOLS"));
      for (const reading of inactive) {
        const row = el("div", "inactive-row");
        const left = el("div", "inactive-left");
        left.appendChild(createToolIcon(reading.tool, true));
        left.appendChild(el("span", "", TOOL_NAMES[reading.tool] || reading.tool));
        if (reading.plan) {
          left.appendChild(el("span", `plan-badge plan-${reading.tool}`, reading.plan));
        }
        row.appendChild(left);
        const right = el("div", "inactive-right");
        right.appendChild(el("span", "inactive-status", STATUS_LABELS[reading.status] || "No quota reading available"));
        const extLink = createExternalLink(reading.tool);
        if (extLink) right.appendChild(extLink);
        row.appendChild(right);
        card.appendChild(row);
      }
      cardsEl.appendChild(card);
    }
  }

  async function fetchUsage() {
    const token = getToken();
    if (!token || isRefreshing) return;
    const epoch = authEpoch;
    const controller = new AbortController();
    const isCurrent = () => authEpoch === epoch && getToken() === token;
    activeUsageAbort = controller;
    isRefreshing = true;
    refreshBtn.classList.add("is-spinning");
    try {
      const res = await fetch("/v1/usage", {
        method: "GET",
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
        signal: controller.signal,
      });
      if (!isCurrent()) return;
      if (res.status === 401) {
        clearAuth();
        showPairScreen("This device was disconnected. Pair it again from your Mac.");
        return;
      }
      if (res.status === 404) {
        lastError = null;
        snapshot = { fetched_at: null, readings: [] };
        renderDashboard();
        return;
      }
      if (!res.ok) {
        lastError = `HTTP ${res.status}`;
        renderDashboard();
        return;
      }
      const data = await res.json();
      if (!isCurrent()) return;
      snapshot = {
        fetched_at: data.fetched_at || null,
        received_at: data.received_at || null,
        readings: Array.isArray(data.readings) ? data.readings : [],
        tool_order: Array.isArray(data.tool_order) ? data.tool_order : null,
      };
      if (data.device) {
        deviceMeta = data.device;
        saveStoredJSON(STORAGE_DEVICE, deviceMeta);
      }
      saveStoredJSON(STORAGE_SNAPSHOT, snapshot);
      lastError = null;
      renderDashboard();
    } catch {
      if (!isCurrent() || controller.signal.aborted) return;
      lastError = "Network error";
      renderDashboard();
    } finally {
      if (activeUsageAbort === controller) {
        activeUsageAbort = null;
        isRefreshing = false;
        refreshBtn.classList.remove("is-spinning");
      }
    }
  }

  function startTimers() {
    stopTimers();
    refreshTimer = setInterval(() => {
      if (document.visibilityState === "visible") fetchUsage();
    }, REFRESH_INTERVAL_MS);
    tickTimer = setInterval(() => {
      if (document.visibilityState === "visible" && !dashboardView.hidden) renderDashboard();
    }, 30_000);
  }

  function stopTimers() {
    if (refreshTimer) {
      clearInterval(refreshTimer);
      refreshTimer = null;
    }
    if (tickTimer) {
      clearInterval(tickTimer);
      tickTimer = null;
    }
  }

  pairForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const label = deviceLabelInput.value.trim() || defaultDeviceName();
    const code = pairCodeInput.value.trim();
    if (!code) return;
    pairSubmit.disabled = true;
    pairNotice.hidden = true;
    try {
      const res = await fetch("/v1/pair/claim", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, label }),
        cache: "no-store",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.token) {
        pairNotice.textContent = data.error || "Pairing failed. Generate a new QR code on your Mac.";
        pairNotice.hidden = false;
        return;
      }
      authEpoch += 1;
      if (activeUsageAbort) {
        activeUsageAbort.abort();
        activeUsageAbort = null;
      }
      isRefreshing = false;
      refreshBtn.classList.remove("is-spinning");
      localStorage.setItem(STORAGE_TOKEN, data.token);
      deviceMeta = { id: data.device_id, label: data.label };
      saveStoredJSON(STORAGE_DEVICE, deviceMeta);
      pairCodeInput.value = "";
      snapshot = null;
      lastError = null;
      renderDashboard();
      startTimers();
      await fetchUsage();
    } catch {
      pairNotice.textContent = "Could not reach relay server.";
      pairNotice.hidden = false;
    } finally {
      pairSubmit.disabled = false;
    }
  });

  refreshBtn.addEventListener("click", () => fetchUsage());
  settingsBtn.addEventListener("click", () => {
    settingsDrawer.hidden = !settingsDrawer.hidden;
  });
  drawerClose.addEventListener("click", () => {
    settingsDrawer.hidden = true;
  });
  orderResetBtn.addEventListener("click", () => {
    localOrder = null;
    try {
      localStorage.removeItem(STORAGE_ORDER);
    } catch {
      // Ignore storage errors.
    }
    renderDashboard();
  });
  unpairBtn.addEventListener("click", async () => {
    const token = getToken();
    if (!token) {
      clearAuth();
      showPairScreen("Device disconnected.");
      return;
    }
    unpairBtn.disabled = true;
    try {
      const res = await fetch("/v1/unpair", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (!res.ok && res.status !== 401) {
        statusBanner.textContent = `Could not disconnect (HTTP ${res.status}). Local credentials were kept so you can retry.`;
        statusBanner.hidden = false;
        return;
      }
      clearAuth();
      showPairScreen("Device disconnected.");
    } catch {
      statusBanner.textContent = "Could not reach relay to disconnect. Local credentials were kept so you can retry.";
      statusBanner.hidden = false;
    } finally {
      unpairBtn.disabled = false;
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && getToken()) {
      fetchUsage();
    }
  });
  darkQuery.addEventListener("change", () => {
    if (!dashboardView.hidden) renderDashboard();
  });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  // Extract one-time pairing secret from URL fragment and wipe it immediately.
  const hash = window.location.hash || "";
  if (hash.startsWith("#pair=")) {
    let codeFromHash = "";
    try {
      codeFromHash = decodeURIComponent(hash.slice("#pair=".length)).trim();
    } catch {
      codeFromHash = "";
    }
    history.replaceState(null, "", window.location.pathname);
    if (codeFromHash) {
      pairCodeInput.value = codeFromHash;
      deviceLabelInput.value = defaultDeviceName();
      if (!getToken()) {
        showPairScreen();
      } else {
        // Explicit new QR scan replaces pairing code cleanly on the pairing screen.
        showPairScreen("Ready to link this device with the scanned QR code.");
      }
      return;
    }
  }

  if (getToken()) {
    renderDashboard();
    startTimers();
    fetchUsage();
  } else {
    showPairScreen();
  }
})();
