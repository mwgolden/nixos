// layout.ts at each level of detail, with and without pins.

import { describe, expect, it } from "vitest";
import type { DiagramModel, DiagramNode } from "../api";
import { applyPins, FRAME_HEAD, layout, networkFrame, portsOf, type Port } from "./layout";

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

describe("portsOf", () => {
  const n = (id: string, kind: DiagramNode["kind"], group: string | null, lines: string[]): DiagramNode =>
    ({ id, kind, group, shape: "box", pending: false, lines });
  const isolated = (dmz: boolean): DiagramModel => ({
    network: "lab", type: "isolated",
    groups: [{ id: "lan", lines: ["LAN 10.1.0.0/24 on vmbr1"] }, ...(dmz ? [{ id: "dmz", lines: ["DMZ"] }] : [])],
    nodes: [
      n("up", "upstream", null, ["home 192.168.1.0/24 on vmbr0", "gateway 192.168.1.1"]),
      n("r", "router", null, ["router, VM 113", "WAN 192.168.1.13", "LAN 10.1.0.1"]),
      n("a", "host", "lan", ["a, VM 1", "webserver, 10.1.0.11"]),
      n("b", "host", "lan", ["b, VM 2", "webserver, 10.1.0.12"]),
      ...(dmz ? [n("p", "host", "dmz", ["p, VM 3", "proxy, 10.1.1.10"])] : []),
    ],
    edges: [
      { from: "up", to: "r", kind: "link", lines: ["ens18 WAN 192.168.1.13"] },
      { from: "r", to: "lan", kind: "link", lines: ["ens19 LAN 10.1.0.1"] },
      ...(dmz ? [{ from: "r", to: "dmz", kind: "link" as const, lines: ["ens20 DMZ 10.1.1.1"] }] : []),
    ],
    pending: [],
  });
  const home: DiagramModel = {
    network: "home", type: "home",
    groups: [{ id: "net", lines: ["home 192.168.1.0/24 on vmbr0"] }],
    nodes: [
      n("gw", "gateway", "net", ["home gateway and DNS", "192.168.1.1"]),
      n("h", "host", "net", ["nats, VM 118", "nats, 192.168.1.18"]),
      n("rl", "router_ref", "net", ["router of lab, VM 113", "WAN 192.168.1.13"]),
    ],
    edges: [{ from: "gw", to: "h", kind: "link", lines: [] }, { from: "gw", to: "rl", kind: "link", lines: [] }],
    pending: [],
  };
  const byId = (ports: Port[]) => new Map(ports.map((p) => [p.id, p]));

  it("puts every port on its card's top or bottom edge, within it", () => {
    for (const m of [isolated(true), isolated(false), home]) {
      const boxes = layout(m);
      for (const p of portsOf(m, boxes).ports) {
        const b = boxes.get(p.node)!;
        expect(p.y).toBe(p.side === "top" ? b.y : b.y + b.h);
        expect(p.x).toBeGreaterThan(b.x);
        expect(p.x).toBeLessThan(b.x + b.w);
      }
    }
  });

  it("gives the router WAN on top and LAN and DMZ below, named from its links", () => {
    const m = isolated(true);
    const p = byId(portsOf(m, layout(m)).ports);
    expect(p.get("r:wan")).toMatchObject({ side: "top", label: "ens18 WAN", zone: "upstream" });
    expect(p.get("r:lan")).toMatchObject({ side: "bottom", label: "ens19 LAN", zone: "lan" });
    expect(p.get("r:dmz")).toMatchObject({ side: "bottom", label: "ens20 DMZ", zone: "dmz" });
    expect(p.get("r:lan")!.x).toBeLessThan(p.get("r:dmz")!.x);
    expect(p.get("up:out")).toMatchObject({ side: "bottom", label: "vmbr0" });
  });

  it("centres the LAN port without a DMZ", () => {
    const m = isolated(false);
    const boxes = layout(m);
    const p = byId(portsOf(m, boxes).ports);
    const r = boxes.get("r")!;
    expect(p.get("r:lan")!.x).toBe(Math.round(r.x + r.w / 2));
    expect(p.has("r:dmz")).toBe(false);
  });

  it("gives each host a NIC on its top edge in its zone", () => {
    const m = isolated(true);
    const p = byId(portsOf(m, layout(m)).ports);
    expect(p.get("a:nic")).toMatchObject({ side: "top", label: "ens18", zone: "lan" });
    expect(p.get("p:nic")).toMatchObject({ zone: "dmz" });
  });

  it("runs each group's bus under its title and above its hosts, fed by the router", () => {
    const m = isolated(true);
    const boxes = layout(m);
    const { buses } = portsOf(m, boxes);
    for (const bus of buses) {
      const g = boxes.get(bus.group)!;
      expect(bus.feed).toBe(`r:${bus.group}`);
      expect(bus.y).toBeGreaterThan(g.y + 41); // below the title's second line
      for (const h of m.nodes.filter((x) => x.group === bus.group)) expect(bus.y).toBeLessThan(boxes.get(h.id)!.y);
      expect(bus.x1).toBeGreaterThan(g.x);
      expect(bus.x2).toBeLessThan(g.x + g.w);
    }
  });

  it("runs a home network's bus between the gateway and the hosts, fed by the gateway", () => {
    const boxes = layout(home);
    const { buses, ports } = portsOf(home, boxes);
    const p = byId(ports);
    expect(buses).toHaveLength(1);
    const gw = boxes.get("gw")!;
    expect(buses[0].feed).toBe("gw:out");
    expect(buses[0].zone).toBe("upstream");
    expect(buses[0].y).toBeGreaterThan(gw.y + gw.h);
    expect(buses[0].y).toBeLessThan(boxes.get("h")!.y);
    expect(p.get("gw:out")).toMatchObject({ side: "bottom" });
    expect(p.get("rl:nic")).toMatchObject({ side: "top", zone: "upstream" });
  });

  it("moves a pinned host's port with it", () => {
    const m = isolated(true);
    const boxes = applyPins(layout(m), m, { a: { x: 1000, y: 900 } });
    const p = byId(portsOf(m, boxes).ports);
    expect(p.get("a:nic")).toMatchObject({ x: 1000 + 115, y: 900 });
  });
});

describe("networkFrame", () => {
  const boxes = layout(model, 2);

  it("holds the router and the groups, with room for its title, and leaves the upstream out", () => {
    const f = networkFrame(model, boxes)!;
    const inside = (id: string) => {
      const b = boxes.get(id)!;
      return b.x >= f.x && b.y >= f.y && b.x + b.w <= f.x + f.w && b.y + b.h <= f.y + f.h;
    };
    for (const id of ["r", "lan", "dmz", "a", "d"]) expect(inside(id), id).toBe(true);
    expect(boxes.get("r")!.y - f.y).toBe(FRAME_HEAD);
    const up = boxes.get("up")!;
    expect(up.y + up.h).toBeLessThan(f.y);
  });

  it("is only drawn on an isolated network", () => {
    expect(networkFrame({ ...model, type: "home" }, boxes)).toBeNull();
    expect(networkFrame({ ...model, nodes: [], groups: [] }, new Map())).toBeNull();
  });
});
