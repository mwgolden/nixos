// icons.ts: a glyph for every node kind, inside its 16 × 16 box.

import { describe, expect, it } from "vitest";
import type { DiagramNode } from "../api";
import { GLYPHS, iconFor, SERVICE_GLYPHS, serviceIcon, TYPE_ICONS } from "./icons";

const KINDS: DiagramNode["kind"][] = ["upstream", "gateway", "router", "host", "router_ref", "upstream_host", "vpn", "ca", "empty"];

describe("icons", () => {
  it("has a glyph for every node kind", () => {
    for (const kind of KINDS) {
      const icon = iconFor({ id: kind, kind, group: null, shape: "box", pending: false, lines: [] });
      expect(icon.kind).toBe("glyph");
      expect(icon.kind === "glyph" && icon.d.length > 0).toBe(true);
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

describe("type icons", () => {
  // Every host type the network files can name: one schema file each.
  const schemas = Object.keys(import.meta.glob("../../../../networks/schema/*.json"));
  const types = schemas.map((p) => p.split("/").pop()!.replace(/\.json$/, ""));

  it("finds the schema types", () => {
    expect(types.length).toBeGreaterThan(5);
    expect(types).toContain("router");
  });

  it("has an icon for every host type in networks/schema", () => {
    const missing = types.filter((t) => !TYPE_ICONS[t]);
    expect(missing, `no icon entry in TYPE_ICONS for: ${missing.join(", ")}`).toEqual([]);
  });

  it("uses a host's type icon, and its kind's glyph without one", () => {
    const host = { id: "h", kind: "host" as const, group: "lan", shape: "box" as const, pending: false, lines: [] };
    expect(iconFor({ ...host, type: "gitea" })).toBe(TYPE_ICONS.gitea);
    expect(iconFor({ ...host, type: "no-such-type" })).toBe(GLYPHS.host);
    expect(iconFor({ ...host, kind: "router_ref" })).toBe(GLYPHS.router_ref);
  });
});

describe("service icons", () => {
  it("draws a route as the web, and known ports as what listens there", () => {
    expect(serviceIcon({ kind: "route", port: 3000 })).toBe(SERVICE_GLYPHS.web);
    expect(serviceIcon({ kind: "forward", port: 443 })).toBe(SERVICE_GLYPHS.web);
    expect(serviceIcon({ kind: "forward", port: 2222 })).toBe(SERVICE_GLYPHS.ssh);
    expect(serviceIcon({ kind: "reach", port: 5432 })).toBe(TYPE_ICONS.postgres);
    expect(serviceIcon({ kind: "forward", port: "8200" })).toBe(TYPE_ICONS.openbao);
  });
  it("falls back to a plug", () => {
    expect(serviceIcon({ kind: "forward", port: 6553 })).toBe(SERVICE_GLYPHS.port);
  });
});
