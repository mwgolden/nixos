// traces.ts: the links drawn as traces between ports, never through a card.

import { describe, expect, it } from "vitest";
import type { DiagramModel, DiagramNode } from "../api";
import { applyPins, layout, type Box } from "./layout";
import type { Point } from "./route";
import { linkTraces } from "./traces";

const n = (id: string, kind: DiagramNode["kind"], group: string | null, lines: string[]): DiagramNode =>
  ({ id, kind, group, shape: "box", pending: false, lines });
const hosts = (group: string, count: number) =>
  Array.from({ length: count }, (_, i) => n(`${group}${i}`, "host", group, [`${group}${i}, VM ${i}`, `webserver, 10.0.0.${i}`, "tcp 80"]));

const isolated: DiagramModel = {
  network: "lab", type: "isolated",
  groups: [{ id: "lan", lines: ["LAN 10.1.0.0/24 on vmbr1", "DHCP"] }, { id: "dmz", lines: ["DMZ", "no DHCP"] }],
  nodes: [
    n("up", "upstream", null, ["home 192.168.1.0/24 on vmbr0", "gateway 192.168.1.1"]),
    n("r", "router", null, ["router, VM 113", "WAN 192.168.1.13", "LAN 10.1.0.1", "DMZ 10.1.1.1"]),
    ...hosts("lan", 7), // three columns, three rows
    ...hosts("dmz", 3),
  ],
  edges: [
    { from: "up", to: "r", kind: "link", lines: ["ens18 WAN 192.168.1.13"] },
    { from: "r", to: "lan", kind: "link", lines: ["ens19 LAN 10.1.0.1"] },
    { from: "r", to: "dmz", kind: "link", lines: ["ens20 DMZ 10.1.1.1"] },
  ],
  pending: [],
};

const home: DiagramModel = {
  network: "home", type: "home",
  groups: [{ id: "net", lines: ["home 192.168.1.0/24 on vmbr0", "gateway"] }],
  nodes: [n("gw", "gateway", "net", ["home gateway and DNS", "192.168.1.1"]), ...hosts("net", 6),
          n("rl", "router_ref", "net", ["router of lab, VM 113", "WAN 192.168.1.13"])],
  edges: [...[0, 1, 2, 3, 4, 5].map((i) => ({ from: "gw", to: `net${i}`, kind: "link" as const, lines: [] })),
          { from: "gw", to: "rl", kind: "link", lines: [] }],
  pending: [],
};

/** Does the segment pass through the inside of the box (not just touch its edge)? */
function through([a, b]: [Point, Point], box: Box) {
  const [x0, x1] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])];
  const [y0, y1] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])];
  return x0 < box.x + box.w - 1 && x1 > box.x + 1 && y0 < box.y + box.h - 1 && y1 > box.y + 1;
}

describe("linkTraces", () => {
  for (const [name, model] of [["isolated", isolated], ["home", home]] as const) {
    it(`never runs a trace through a card (${name})`, () => {
      const boxes = layout(model);
      const { traces } = linkTraces(model, boxes);
      for (const t of traces) {
        const pts = t.route.points;
        for (let i = 1; i < pts.length; i++) {
          for (const node of model.nodes) {
            const b = boxes.get(node.id)!;
            expect(through([pts[i - 1], pts[i]], b), `${t.id} through ${node.id}`).toBe(false);
          }
        }
      }
    });

    it(`drops to every host's jack (${name})`, () => {
      const boxes = layout(model);
      const { traces, ports } = linkTraces(model, boxes);
      for (const p of ports.filter((p) => p.role === "nic")) {
        const drop = traces.find((t) => t.id === `drop:${p.node}`)!;
        expect(drop.route.points[drop.route.points.length - 1]).toEqual([p.x, p.y]);
        expect(drop.node).toBe(p.node);
      }
    });
  }

  it("feeds each group's bus from the router, entering from above", () => {
    const boxes = layout(isolated);
    const { traces, buses } = linkTraces(isolated, boxes);
    for (const g of ["lan", "dmz"]) {
      const feed = traces.find((t) => t.id === `feed:${g}`)!;
      const bus = buses.find((b) => b.group === g)!;
      const last = feed.route.points[feed.route.points.length - 1];
      expect(last[1]).toBe(bus.y);
      expect(last[0]).toBeGreaterThanOrEqual(bus.x1);
      expect(last[0]).toBeLessThanOrEqual(bus.x2);
      expect(feed.edge).toBe(isolated.edges.findIndex((e) => e.to === g));
      expect(feed.route.fallback).toBe(false);
    }
  });

  it("links upstream to the router's WAN jack", () => {
    const boxes = layout(isolated);
    const { traces } = linkTraces(isolated, boxes);
    const wan = traces.find((t) => t.edge === 0)!;
    const r = boxes.get("r")!;
    expect(wan.route.points[wan.route.points.length - 1][1]).toBe(r.y);
    expect(wan.zone).toBe("upstream");
  });

  it("gives each home drop its own gateway link", () => {
    const { traces } = linkTraces(home, layout(home));
    home.edges.forEach((e, i) => expect(traces.find((t) => t.id === `drop:${e.to}`)!.edge).toBe(i));
  });

  it("falls back to an elbow for a dragged host, still ending at its jack", () => {
    const pins = { lan4: { x: 40, y: -300 } };
    const boxes = applyPins(layout(isolated), isolated, pins);
    const { traces } = linkTraces(isolated, boxes, new Set(Object.keys(pins)));
    const drop = traces.find((t) => t.id === "drop:lan4")!;
    expect(drop.route.fallback).toBe(true);
    expect(drop.route.points[drop.route.points.length - 1]).toEqual([40 + 115, -300]);
  });
});
