// icons.ts: a glyph for every node kind, inside its 16 × 16 box.

import { describe, expect, it } from "vitest";
import type { DiagramNode } from "../api";
import { GLYPHS, iconFor } from "./icons";

const KINDS: DiagramNode["kind"][] = ["upstream", "gateway", "router", "host", "router_ref", "upstream_host", "vpn", "ca", "empty"];

describe("icons", () => {
  it("has a glyph for every node kind", () => {
    for (const kind of KINDS) {
      const icon = iconFor({ id: kind, kind, group: null, shape: "box", pending: false, lines: [] });
      expect(icon.kind).toBe("glyph");
      expect(icon.d.length).toBeGreaterThan(0);
    }
  });

  it("keeps each glyph's absolute points inside 0–16", () => {
    for (const [kind, glyph] of Object.entries(GLYPHS)) {
      // Absolute M, L and A end points; relative steps are checked by drawing, not here.
      for (const m of glyph.d.matchAll(/([ML])\s*(-?[\d.]+)[ ,](-?[\d.]+)/g)) {
        for (const v of [Number(m[2]), Number(m[3])]) {
          expect(v, `${kind}: ${m[0]}`).toBeGreaterThanOrEqual(0);
          expect(v, `${kind}: ${m[0]}`).toBeLessThanOrEqual(16);
        }
      }
    }
  });
});
