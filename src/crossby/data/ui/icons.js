/**
 * Crossby's icons, for its own page and the apps built on it. An app serves this file as it
 * is, see `icons_script()` in crossby.api.
 *
 * Every drawing is decorative: keep the name beside it. Colors follow the page's
 * `color-scheme`.
 *
 * Participant icons: Lucide (https://lucide.dev), Copyright (c) 2026 Lucide Icons and
 * Contributors, ISC License. Some derive from Feather, Copyright (c) 2013-present Cole Bemis,
 * MIT License. Full notices: LICENSES/lucide.txt, which ships with the Python package.
 */

/* ---------- AI tools: the drawings of the usage bar, 16 x 16 ---------- */

const line = (d, color, width) => ["path", { d, fill: "none", stroke: color, "stroke-width": width,
  "stroke-linecap": "round", "stroke-linejoin": "round" }];
const area = (d, color) => ["path", { d, fill: color }];
const disc = (r, more) => ["circle", { cx: 8, cy: 8, r, ...more }];
const box = (x, y, width, height, rx, fill, more) => ["rect", { x, y, width, height, rx, fill, ...more }];

const ORANGE = "light-dark(#d96643, #f08c6a)", GREEN = "light-dark(#059669, #34d399)";
const INK = "light-dark(#334155, #e2e8f0)", ON_GROK = "light-dark(#ffffff, #0f172a)";
const STAR = [area("M8 .8C8.7 5.2 10.8 7.3 15.2 8 10.8 8.7 8.7 10.8 8 15.2 7.3 10.8 5.2 8.7.8 8 5.2 7.3 7.3 5.2 8 .8Z", "sweep")];

const TOOLS = new Map(Object.entries({
  claude: [line("M8 1.8v12.4M1.8 8h12.4M3.5 3.5l9 9m0-9-9 9", ORANGE, 1.85), disc(2.1, { fill: ORANGE })],
  codex: Array.from({ length: 6 }, (_, turn) => box(-1.1, -6.3, 4.5, 8.6, 2.25, "none",
    { stroke: GREEN, "stroke-width": 1.25, transform: `translate(8 8) rotate(${turn * 60})` })),
  copilot: [box(.8, 3, 14.4, 10, 4.8, "light-dark(#6d28d9, #8b5cf6)"), box(2.5, 4.9, 11, 6.2, 3.1, "#1e1b4b", { "fill-opacity": .36 }),
    box(4.5, 6.3, 2.3, 3.5, 1.15, "#fff"), box(9.2, 6.3, 2.3, 3.5, 1.15, "#fff")],
  antigravity: STAR,
  "antigravity-cli": STAR,
  opencode: [line("M4 2h8v12H4zM6.5 4.5h3v7h-3z", INK, 1.55)],
  cursor: [area("M8 1.2l6.2 3.5L8 8.2 1.8 4.7Z", "light-dark(#0284c7, #38bdf8)"),
    area("M1.8 4.7 8 8.2v6.6l-6.2-3.5Z", "light-dark(#1e293b, #94a3b8)"),
    area("M14.2 4.7 8 8.2v6.6l6.2-3.5Z", "light-dark(#475569, #e2e8f0)")],
  grok: [disc(6.8, { fill: "light-dark(#111827, #f8fafc)" }), disc(3.6, { fill: "none", stroke: ON_GROK, "stroke-width": 1.6 }),
    line("M4 12.2l8.2-8.4", ON_GROK, 1.85)],
  vscode: [line("m2 5 2-2 7 6.5v-8L14 3v10l-3 1.5v-8L4 13l-2-2 3-3-3-3Z", "light-dark(#0369a1, #38bdf8)", 1.3)],
  // Someone who takes part without a tool.
  human: [["circle", { cx: 8, cy: 5.2, r: 2.9, fill: INK }], area("M2.4 14a5.6 5.1 0 0 1 11.2 0Z", INK)],
}));
/** Any other tool: a terminal. */
const TERMINAL = [line("M1.5 2.5h13v11h-13zM4 5.5 6.5 8 4 10.5M8.5 10.5h3", INK, 1.55)];

/* ---------- Participants and review lenses: one line path each, 24 x 24 ---------- */

const PARTICIPANTS = new Map(Object.entries({
  analyst: "M3 3v16a2 2 0 0 0 2 2h16M18 17V9M13 17V5M8 17v-3",
  architect: "m12.99 6.74 1.93 3.44M19.136 12a10 10 0 0 1-14.271 0M21 21l-2.16-3.84M3 21l8.02-14.26M14 5a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z",
  buyer: "M2.05 2.05l1.099-.028a1 1 0 0 1 1.008.815l2.69 14.347A1 1 0 0 0 7.83 18H18M4.563 5h16.435a1 1 0 0 1 .981 1.204l-1.026 6.226A2 2 0 0 1 18.962 14H6.25M20 20a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM10 20a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z",
  concurrency: "M18 14l4 4-4 4M18 2l4 4-4 4M2 18h1.973a4 4 0 0 0 3.3-1.7l5.454-8.6a4 4 0 0 1 3.3-1.7H22M2 6h1.972a4 4 0 0 1 3.6 2.2M22 18h-6.041a4 4 0 0 1-3.3-1.8l-.359-.45",
  "config-rollout": "M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09M9 12a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.4 22.4 0 0 1-4 2zM9 12H4s.55-3.03 2-4c1.62-1.08 5 .05 5 .05",
  correctness: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0ZM8 12.3l2.8 2.8L16 9.5",
  cto: "m10.065 12.493-6.18 1.318a.934.934 0 0 1-1.108-.702l-.537-2.15a1.07 1.07 0 0 1 .691-1.265l13.504-4.44M13.56 11.747l4.332-.924M16 21l-3.105-6.21M16.485 5.94a2 2 0 0 1 1.455-2.425l1.09-.272a1 1 0 0 1 1.212.727l1.515 6.06a1 1 0 0 1-.727 1.213l-1.09.272a2 2 0 0 1-2.425-1.455zM6.158 8.633l1.114 4.456M8 21l3.105-6.21M14 13a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z",
  "data-contracts": "M21 5a9 3 0 1 1-18 0 9 3 0 0 1 18 0ZM3 5v14a9 3 0 0 0 18 0V5M3 12a9 3 0 0 0 18 0",
  delivery: "M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73zM12 22V12M3.29 7L12 12 20.71 7M7.5 4.27l9 5.15",
  designer: "m18 13-.654-4.736a4 4 0 0 0-2.756-3.266l-9.163-2.9a2 2 0 0 0-2.017.493l-.82.819a2 2 0 0 0-.492 2.017l2.9 9.163a4 4 0 0 0 3.266 2.756L13 18M18.648 12.352a1.205 1.205 0 0 1 1.704 0l1.296 1.296a1.205 1.205 0 0 1 0 1.704l-6.296 6.296a1.205 1.205 0 0 1-1.704 0l-1.296-1.296a1.205 1.205 0 0 1 0-1.704zM3 3l6.586 6.586M13 11a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z",
  editor: "M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7M18.375 2.625a1 1 0 0 1 3 3l-9.013 9.014a2 2 0 0 1-.853.505l-2.873.84a.5.5 0 0 1-.62-.62l.84-2.873a2 2 0 0 1 .506-.852z",
  "error-handling": "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4.93 4.93l4.24 4.24M14.83 9.17l4.24-4.24M14.83 14.83l4.24 4.24M9.17 14.83l-4.24 4.24",
  expert: "M21.42 10.922a1 1 0 0 0-.019-1.838L12.83 5.18a2 2 0 0 0-1.66 0L2.6 9.08a1 1 0 0 0 0 1.832l8.57 3.908a2 2 0 0 0 1.66 0zM22 10v6M6 12.5V16a6 3 0 0 0 12 0v-3.5",
  interfaces: "M15.39 4.39a1 1 0 0 0 1.68-.474 2.5 2.5 0 1 1 3.014 3.015 1 1 0 0 0-.474 1.68l1.683 1.682a2.414 2.414 0 0 1 0 3.414L19.61 15.39a1 1 0 0 1-1.68-.474 2.5 2.5 0 1 0-3.014 3.015 1 1 0 0 1 .474 1.68l-1.683 1.682a2.414 2.414 0 0 1-3.414 0L8.61 19.61a1 1 0 0 0-1.68.474 2.5 2.5 0 1 1-3.014-3.015 1 1 0 0 0 .474-1.68l-1.683-1.682a2.414 2.414 0 0 1 0-3.414L4.39 8.61a1 1 0 0 1 1.68.474 2.5 2.5 0 1 0 3.014-3.015 1 1 0 0 1-.474-1.68l1.683-1.682a2.414 2.414 0 0 1 3.414 0z",
  lead: "M4 18h16M5 15 3.5 6.5 9 10l3-6 3 6 5.5-3.5L19 15z",
  operations: "M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2",
  performance: "M12 14l4-4M3.34 19a10 10 0 1 1 17.32 0",
  product: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0ZM17.5 12a5.5 5.5 0 1 1-11 0 5.5 5.5 0 0 1 11 0ZM13.5 12a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Z",
  reviewer: "M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
  security: "M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1zM9 12l2 2 4-4",
  skeptic: "M10 15a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM22 15a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM14 15a2 2 0 0 0-2-2 2 2 0 0 0-2 2M2.5 13 5 7c.7-1.3 1.4-2 3-2M21.5 13 19 7c-.7-1.3-1.5-2-3-2",
  support: "M3 11h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zm0 0a9 9 0 1 1 18 0m0 0v5a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2zM21 16v2a4 4 0 0 1-4 4h-5",
  synthesizer: "M8 6l4-4 4 4M12 2v10.3a4 4 0 0 1-1.172 2.872L4 22M20 22l-5-5",
  tester: "M12 20v-9M14 7a4 4 0 0 1 4 4v3a6 6 0 0 1-12 0v-3a4 4 0 0 1 4-4zM14.12 3.88 16 2M21 21a4 4 0 0 0-3.81-4M21 5a4 4 0 0 1-3.55 3.97M22 13h-4M3 21a4 4 0 0 1 3.81-4M3 5a4 4 0 0 0 3.55 3.97M6 13H2M8 2l1.88 1.88M9 7.13V6a3 3 0 1 1 6 0v1.13",
}));

/* ---------- drawing ---------- */

function make(tag, attributes, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

let sweeps = 0;

/** The mark of an AI tool, by its ID. A tool without one shows a terminal. */
export function toolIcon(tool) {
  const shapes = (TOOLS.get(tool) ?? TERMINAL).flatMap(([tag, attributes]) => {
    if (attributes.fill !== "sweep") return [make(tag, attributes)];
    // Each drawing owns its gradient. A shared one disappears with the element it was drawn in.
    const id = `tool-sweep-${sweeps += 1}`;
    const stops = [[0, "#3b82f6"], [.55, "#6366f1"], [1, "#ec4899"]];
    return [
      make("linearGradient", { id, x1: 0, y1: 0, x2: 1, y2: 1 },
        ...stops.map(([offset, color]) => make("stop", { offset, "stop-color": color }))),
      make(tag, { ...attributes, fill: `url(#${id})` }),
    ];
  });
  return make("svg", { viewBox: "0 0 16 16", class: "ai-tool-icon", "aria-hidden": "true", "data-tool": tool }, ...shapes);
}

/** The names `participantIcon` can draw, in alphabetical order. */
export const participantIcons = Object.freeze([...PARTICIPANTS.keys()]);

/** An icon in the color of the text around it, or null for a name that has none. */
export function participantIcon(name) {
  const d = PARTICIPANTS.get(name);
  return d ? make("svg", { viewBox: "0 0 24 24", class: "participant-icon", "aria-hidden": "true", "data-icon": name,
    fill: "none", stroke: "currentColor", "stroke-width": 1.9, "stroke-linecap": "round", "stroke-linejoin": "round" },
  make("path", { d })) : null;
}
