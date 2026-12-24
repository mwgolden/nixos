// Checks the contrast of the UI's colour tokens in light and dark mode
// (docs/plans/NETWORK-MAP-LOOK.md 2.1). It reads the values from
// src/styles.css, resolves var() references the way the cascade would for
// the page and for the map (.network-graph), and fails when a pair is under
// its minimum: 4.5:1 for text, 3:1 for lines, dots and borders that carry
// meaning. Run by npm run build, or alone with npm run contrast.

import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../src/styles.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

/** The custom properties declared in the rule with exactly this selector (every such rule, in order). */
function block(selector) {
  const out = {};
  const re = /([^{}]+)\{([^{}]*)\}/g;
  for (let m; (m = re.exec(css)); ) {
    if (m[1].trim() !== selector) continue;
    for (const d of m[2].matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out[d[1]] = d[2].trim();
  }
  return out;
}

const LIGHT_ROOT = ':root, :root[data-theme="light"]';
const DARK_ROOT = ':root[data-theme="dark"]';
const MAP = ".network-graph";
const DARK_MAP = ':root[data-theme="dark"] .network-graph';

// Scopes from outermost to innermost. A map scope's declarations see the
// page's values for anything they don't set themselves.
const SCOPES = {
  light: [block(LIGHT_ROOT)],
  dark: [block(LIGHT_ROOT), block(DARK_ROOT)],
};
SCOPES["light map"] = [...SCOPES.light, block(MAP)];
SCOPES["dark map"] = [...SCOPES.dark, block(MAP), block(DARK_MAP)];

function resolve(scopes, name, depth = 0) {
  if (depth > 10) throw new Error(`${name}: var() loop`);
  // Merge the scopes in order, so an inner one overrides; var() resolves on the merged set.
  const merged = Object.assign({}, ...scopes);
  const value = merged[name];
  if (value === undefined) throw new Error(`${name} isn't defined`);
  const ref = value.match(/^var\((--[\w-]+)\)$/);
  return ref ? resolve(scopes, ref[1], depth + 1) : value;
}

function rgb(hex, name) {
  const m = hex.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
  if (!m) throw new Error(`${name} is ${hex}, not a #hex colour the check can read`);
  const h = m[1].length === 3 ? [...m[1]].map((c) => c + c).join("") : m[1];
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
}
const luminance = ([r, g, b]) =>
  [r, g, b].map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)).reduce((a, c, i) => a + c * [0.2126, 0.7152, 0.0722][i], 0);
function ratio(a, b) {
  const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}

const TEXT = 4.5;
const MARK = 3;
// [foreground, background, minimum]
const PAGE = [
  ...["--bg", "--surface"].flatMap((bg) => [["--text", bg, TEXT], ["--muted", bg, TEXT], ["--accent", bg, TEXT]]),
  ["--text", "--code-bg", TEXT],
  ["--ok", "--ok-bg", TEXT], ["--warn", "--warn-bg", TEXT], ["--bad", "--bad-bg", TEXT],
  ["--bad", "--surface", TEXT], ["--accent", "--code-bg", TEXT],
  ...["--run", "--stop", "--missing"].map((c) => [c, "--surface", MARK]),
];
const ZONES = ["--zone-upstream", "--zone-lan", "--zone-dmz", "--zone-vpn", "--zone-transit", "--zone-other"];
const MAP_PAIRS = [
  ...["--map-bg", "--map-panel", "--map-panel2"].flatMap((bg) => [
    ["--map-text", bg, TEXT], ["--map-muted", bg, TEXT], ["--map-mono", bg, TEXT], ["--map-section", bg, TEXT],
  ]),
  ["--map-text", "--map-chip", TEXT], ["--map-muted", "--map-chip", TEXT],
  ["--map-faint", "--map-panel", MARK], ["--map-faint", "--map-bg", MARK],
  ["--map-selection", "--map-bg", MARK], ["--map-selection", "--map-panel", MARK],
  // Zone colours are also used for group titles, so they're held to the text minimum.
  // Zone names are text on the canvas (group titles) and on panels (the Networks panel); icon glyphs sit on chips.
  ...ZONES.flatMap((z) => [[z, "--map-bg", TEXT], [z, "--map-panel", TEXT], [z, "--map-chip", MARK]]),
  ["--missing", "--map-chip", MARK],
  ...["--run", "--stop", "--missing"].map((c) => [c, "--map-panel", MARK]),
  ...["--edge-link", "--edge-flow", "--edge-blocked", "--edge-uses"].map((c) => [c, "--map-bg", MARK]),
  // The page's marks and overlay colours, drawn on the map.
  // Inside the map, --ok, --warn, --bad and their -bg point at the map's own (--map-ok and the rest).
  ["--ok", "--ok-bg", TEXT], ["--warn", "--warn-bg", TEXT], ["--bad", "--bad-bg", TEXT],
  ["--map-selection", "--map-new-bg", TEXT], ["--map-text", "--map-new-bg", TEXT],
  ...["--ok-bg", "--bad-bg", "--map-chip"].flatMap((bg) => [["--map-text", bg, TEXT], ["--map-muted", bg, TEXT], ["--map-mono", bg, TEXT]]),
  ...["--ok", "--bad", "--warn"].map((c) => [c, "--map-panel", MARK]),
];

let failed = 0;
for (const [scope, pairs] of [["light", PAGE], ["dark", PAGE], ["light map", MAP_PAIRS], ["dark map", MAP_PAIRS]]) {
  for (const [fg, bg, min] of pairs) {
    let r;
    try {
      r = ratio(rgb(resolve(SCOPES[scope], fg), fg), rgb(resolve(SCOPES[scope], bg), bg));
    } catch (e) {
      console.error(`${scope}: ${e.message}`);
      failed++;
      continue;
    }
    if (r < min) {
      console.error(`${scope}: ${fg} on ${bg} is ${r.toFixed(2)}:1, under ${min}:1`);
      failed++;
    }
  }
}
if (failed) {
  console.error(`contrast: ${failed} pair${failed === 1 ? "" : "s"} failed`);
  process.exit(1);
}
console.log("contrast: every token pair passes in light and dark mode");
