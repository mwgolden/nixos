// traces.ts: the links drawn as traces between ports, never through a card.

import { describe, expect, it } from "vitest";
import type { DiagramModel, DiagramNode } from "../api";
import { applyPins, layout, type Box } from "./layout";
import type { Point } from "./route";
import { layoutLabels, type EdgeLabel } from "./labels";
import { linkTraces, networkTraces } from "./traces";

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

// The lab network's edges (routes, a port forward, certificates, outbound NAT, a block, a VPN).
function labModel(): DiagramModel {
  return {
    network: "lab", type: "isolated",
    groups: [{ id: "lan", lines: ["LAN 10.1.0.0/24 on vmbr1", "DHCP"] }, { id: "dmz", lines: ["DMZ 10.1.1.0/24 on vmbr4", "no DHCP"] }],
    nodes: [
      n("up", "upstream", null, ["home 192.168.1.0/24 on vmbr0", "gateway 192.168.1.1"]),
      n("r", "router", null, ["router, VM 113", "WAN 192.168.1.13", "LAN 10.1.0.1", "DMZ 10.1.1.1", "NAT"]),
      n("pg", "host", "lan", ["postgres, VM 112", "postgres, 10.1.0.12", "tcp 5432"]),
      n("gt", "host", "lan", ["gitea, VM 114", "gitea, 10.1.0.14", "tcp 3000"]),
      n("ws", "host", "lan", ["webserver-lab, VM 111", "webserver, 10.1.0.11", "tcp 80"]),
      n("px", "host", "dmz", ["proxy, VM 116", "proxy, 10.1.1.10", "tcp 443, tcp 80"]),
      n("ca", "ca", null, ["TLS root home.openbao", "intermediate pki-lab"]),
      n("vpn", "vpn", null, ["VPN clients", "10.201.0.0/24", "desktop"]),
    ],
    edges: [
      { from: "up", to: "r", kind: "link", lines: ["ens18 WAN 192.168.1.13"] },
      { from: "r", to: "lan", kind: "link", lines: ["ens19 LAN 10.1.0.1"] },
      { from: "r", to: "dmz", kind: "link", lines: ["ens20 DMZ 10.1.1.1"] },
      { from: "up", to: "px", kind: "flow", lines: ["external routes 192.168.1.13:443"] },
      { from: "up", to: "pg", kind: "flow", lines: ["port forward tcp 192.168.1.13:5432"] },
      { from: "px", to: "gt", kind: "flow", lines: ["route git (external), tcp 3000"] },
      { from: "px", to: "ws", kind: "flow", lines: ["route www (external), tcp 80"] },
      { from: "ca", to: "lan", kind: "flow", lines: ["certificates"] },
      { from: "ca", to: "dmz", kind: "flow", lines: ["certificates"] },
      { from: "lan", to: "up", kind: "flow", lines: ["outbound, NAT through 192.168.1.13"] },
      { from: "lan", to: "up", kind: "blocked", lines: ["blocked: 10.0.0.0/8"] },
      { from: "vpn", to: "r", kind: "flow", lines: ["udp 192.168.1.13:51820"] },
      { from: "px", to: "gt", kind: "flow", lines: ["route code (external), tcp 3000"] },
    ],
    pending: [],
  };
}

/** An isolated network with no DMZ: its router has one jack below. */
function noDmz(): DiagramModel {
  const m = labModel();
  return {
    ...m,
    groups: m.groups.filter((g) => g.id === "lan"),
    nodes: m.nodes.filter((x) => x.group !== "dmz"),
    edges: m.edges.filter((e) => !["dmz", "px"].includes(e.from) && !["dmz", "px"].includes(e.to)),
  };
}

describe("networkTraces: flows and the rest", () => {
  const lab = labModel();

  /** Two segments on one line (same x, or same y) that overlap by more than a point. */
  function overlap([a, b]: [Point, Point], [c, d]: [Point, Point]) {
    if (a[0] === b[0] && c[0] === d[0] && a[0] === c[0]) {
      return Math.min(Math.max(a[1], b[1]), Math.max(c[1], d[1])) - Math.max(Math.min(a[1], b[1]), Math.min(c[1], d[1])) > 1;
    }
    if (a[1] === b[1] && c[1] === d[1] && a[1] === c[1]) {
      return Math.min(Math.max(a[0], b[0]), Math.max(c[0], d[0])) - Math.max(Math.min(a[0], b[0]), Math.min(c[0], d[0])) > 1;
    }
    return false;
  }
  const segs = (pts: Point[]) => pts.slice(1).map((p, i) => [pts[i], p] as [Point, Point]);

  for (const level of [2, 3] as const) {
    it(`draws no two edges on the same line (level ${level})`, () => {
      const boxes = layout(lab, level);
      const { traces } = networkTraces(lab, boxes, { level });
      for (let i = 0; i < traces.length; i++) {
        for (let j = i + 1; j < traces.length; j++) {
          const [t, u] = [traces[i], traces[j]];
          if (t.kind === "link" && u.kind === "link") continue; // a bus's drops share it by design
          for (const p of segs(t.route.points)) {
            for (const q of segs(u.route.points)) expect(overlap(p, q), `${t.id} on ${u.id}`).toBe(false);
          }
        }
      }
    });

    it(`runs no flow through a card (level ${level})`, () => {
      const boxes = layout(lab, level);
      for (const t of networkTraces(lab, boxes, { level }).traces) {
        for (const s of segs(t.route.points)) {
          for (const node of lab.nodes) expect(through(s, boxes.get(node.id)!), `${t.id} through ${node.id}`).toBe(false);
        }
      }
    });
  }

  it("takes upstream ↔ LAN and DMZ edges through the router, with the arrow on the last piece", () => {
    const boxes = layout(lab);
    const { traces } = networkTraces(lab, boxes);
    const pieces = traces.filter((t) => t.edges.includes(3)); // up → proxy
    expect(pieces).toHaveLength(2);
    const r = boxes.get("r")!;
    expect(pieces[0].route.points[pieces[0].route.points.length - 1][1]).toBe(r.y);
    expect(pieces[1].route.points[0][1]).toBe(r.y + r.h);
    expect(pieces.map((p) => p.last)).toEqual([false, true]);
  });

  it("merges edges of a kind between the same pair below level 3", () => {
    const merged = networkTraces(lab, layout(lab, 2), { level: 2 }).traces.filter((t) => t.edges.includes(5));
    expect(merged).toHaveLength(1);
    expect(merged[0].edges).toEqual([5, 12]);
    const apart = networkTraces(lab, layout(lab, 3), { level: 3 }).traces.filter((t) => t.edges.includes(5) || t.edges.includes(12));
    expect(apart).toHaveLength(2);
    // The outbound flow and the block share a pair but not a kind: never merged.
    expect(networkTraces(lab, layout(lab, 2), { level: 2 }).traces.filter((t) => t.edges.includes(9) && t.edges.includes(10))).toHaveLength(0);
  });

  it("marks the VPN's edges and hides uses unless asked", () => {
    const withUses: DiagramModel = { ...lab, edges: [...lab.edges, { from: "gt", to: "pg", kind: "uses", lines: ["postgres"] }] };
    const boxes = layout(withUses);
    const off = networkTraces(withUses, boxes).traces;
    expect(off.some((t) => t.kind === "uses")).toBe(false);
    expect(off.find((t) => t.edges.includes(11))!.vpn).toBe(true);
    expect(networkTraces(withUses, boxes, { uses: true }).traces.some((t) => t.kind === "uses")).toBe(true);
  });
});

describe("edge labels on the traces", () => {
  const width = (l: EdgeLabel) => 12 + 6 * (l.edges.length > 1 ? 8 : Math.max(...l.edges.map((i) => edgeLabelText(i, l))));
  let current: DiagramModel;
  const edgeLabelText = (i: number, _l: EdgeLabel) => current.edges[i].lines.join(" · ").length;
  const boxOf = ([x, y]: [number, number], w: number): Box => ({ x: x - w / 2, y: y - 10, w, h: 20 });
  const meets = (a: Box, b: Box) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

  for (const [name, model] of [["lab", labModel()], ["isolated", isolated], ["home", home], ["no DMZ", noDmz()]] as const) {
    it(`places no two labels over each other at level 2 (${name}), even with a flow lit`, () => {
      current = model;
      const boxes = layout(model, 2);
      const { traces } = networkTraces(model, boxes, { level: 2 });
      const flows = [-1, ...model.edges.map((e, i) => (e.kind === "link" ? -1 : i)).filter((i) => i >= 0)];
      for (const lit of flows) {
        const { shown, at } = layoutLabels(model, traces, boxes, { level: 2, hot: (es) => es.includes(lit), width, titleWidth: (t) => t.length * 7 });
        const placed = shown.map(([k, l]) => boxOf(at.get(k)!, width(l)));
        for (let i = 0; i < placed.length; i++) for (let j = i + 1; j < placed.length; j++) {
          expect(meets(placed[i], placed[j]), `${shown[i][0]} on ${shown[j][0]} (lit ${lit})`).toBe(false);
        }
      }
    });
  }

  it("shows no labels at level 1", () => {
    const m = labModel();
    const boxes = layout(m, 1);
    const { shown } = layoutLabels(m, networkTraces(m, boxes, { level: 1 }).traces, boxes, { level: 1, hot: () => true, width: () => 50, titleWidth: () => 50 });
    expect(shown).toHaveLength(0);
  });
});

describe("traces of a dragged host", () => {
  it("keeps every trace of a dragged host attached to it, wherever it goes", () => {
    const m = labModel();
    for (const at of [{ x: 1200, y: 600 }, { x: -400, y: -200 }, { x: 600, y: 200 }]) {
      const pins = { px: at };
      const boxes = applyPins(layout(m), m, pins);
      const b = boxes.get("px")!;
      const { traces } = networkTraces(m, boxes, { pinned: new Set(Object.keys(pins)) });
      const touching = traces.filter((t) => t.node === "px" || t.edges.some((i) => m.edges[i].from === "px" || m.edges[i].to === "px"));
      expect(touching.length).toBeGreaterThan(0);
      for (const t of touching) {
        const ends = [t.route.points[0], t.route.points[t.route.points.length - 1]];
        // Pieces through the router end at the router; every other end that belongs to px is on its edge.
        const onPx = ends.filter(([x, y]) => x >= b.x - 0.5 && x <= b.x + b.w + 0.5 && y >= b.y - 0.5 && y <= b.y + b.h + 0.5);
        const onEdge = onPx.every(([x, y]) => Math.abs(y - b.y) < 0.5 || Math.abs(y - b.y - b.h) < 0.5 || Math.abs(x - b.x) < 0.5 || Math.abs(x - b.x - b.w) < 0.5);
        expect(onEdge).toBe(true);
        if (t.node === "px" || t.edges.some((i) => m.edges[i].to === "px" && (t.last || m.edges[i].from !== "up"))) expect(onPx.length).toBeGreaterThan(0);
      }
    }
  });

  it("lets a home bus carry every gateway link, and an isolated bus its router link", () => {
    expect(networkTraces(home, layout(home)).buses[0].edges.sort()).toEqual(home.edges.map((_, i) => i).sort());
    const lab = labModel();
    const lan = networkTraces(lab, layout(lab)).buses.find((b) => b.group === "lan")!;
    expect(lan.edges).toEqual([1]);
  });

  it("names the group a feed serves", () => {
    const lab = labModel();
    expect(networkTraces(lab, layout(lab)).traces.find((t) => t.id === "feed:dmz")!.group).toBe("dmz");
  });
});
