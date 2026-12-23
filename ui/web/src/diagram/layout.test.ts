// layout.ts at each level of detail, with and without pins.

import { describe, expect, it } from "vitest";
import type { DiagramModel, DiagramNode } from "../api";
import { applyPins, layout } from "./layout";

const host = (id: string, group: string, extra: string[] = []): DiagramNode => ({
  id, kind: "host", group, shape: "box", pending: false, name: id, type: "webserver",
  lines: [`${id}, VM 1`, `webserver, 10.0.0.1`, "tcp 80", ...extra],
});

const model: DiagramModel = {
  network: "t", type: "isolated",
  groups: [{ id: "lan", lines: ["LAN"] }, { id: "dmz", lines: ["DMZ"] }],
  nodes: [
    { id: "up", kind: "upstream", group: null, shape: "box", pending: false, lines: ["home 192.168.1.0/24 on vmbr0", "gateway 192.168.1.1"] },
    { id: "r", kind: "router", group: null, shape: "box", pending: false, name: "router", type: "router",
      lines: ["router, VM 2", "WAN 192.168.1.2", "LAN 10.0.0.1", "NAT, firewall"] },
    host("a", "lan", ["not deployed"]), host("b", "lan"), host("c", "lan"), host("d", "dmz"),
  ],
  edges: [],
  pending: [],
};

describe("layout by level", () => {
  const at = [1, 2, 3].map((l) => layout(model, l as 1 | 2 | 3));

  it("makes cards shorter at lower levels", () => {
    const h = at.map((b) => b.get("a")!.h);
    expect(h[0]).toBeLessThan(h[1]);
    expect(h[1]).toBeLessThan(h[2]);
  });

  it("keeps every card's x the same at every level", () => {
    for (const n of model.nodes) {
      expect(new Set(at.map((b) => b.get(n.id)!.x)).size).toBe(1);
    }
  });

  it("keeps cards inside their groups at every level", () => {
    for (const boxes of at) {
      for (const n of model.nodes.filter((n) => n.group)) {
        const g = boxes.get(n.group!)!;
        const b = boxes.get(n.id)!;
        expect(b.y).toBeGreaterThanOrEqual(g.y);
        expect(b.y + b.h).toBeLessThanOrEqual(g.y + g.h);
      }
    }
  });

  it("keeps a pinned card where it was left at every level", () => {
    const pins = { b: { x: 900, y: 700 } };
    for (const l of [1, 2, 3] as const) {
      const boxes = applyPins(layout(model, l), model, pins);
      expect(boxes.get("b")).toMatchObject({ x: 900, y: 700 });
      const g = boxes.get("lan")!;
      expect(g.x + g.w).toBeGreaterThanOrEqual(900);
    }
  });
});
