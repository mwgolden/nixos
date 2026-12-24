// A transit gateway on the map (docs/plans/completed/TRANSIT-GATEWAY.md): a transit
// network's layout and cables, an attached network's transit nodes and the
// router's transit jack, their zones and cards, and the Transit access item.

import { describe, expect, it } from "vitest";
import type { DiagramModel, DiagramNode, Overview } from "../api";
import { cardOf, zoneOf } from "./card";
import { changesFor, itemLabel, targetsFor, transitTargets } from "./drop";
import { layout, portsOf } from "./layout";
import { networkTraces } from "./traces";

const node = (n: Partial<DiagramNode> & { id: string; kind: DiagramNode["kind"] }): DiagramNode =>
  ({ group: null, shape: "box", pending: false, lines: [n.id], ...n });

const attachment = (net: string, vlan: number) => node({
  id: `att_${net}`, kind: "attachment", network: net, vlan, link: "10.255.0.0/30", peer: "10.255.0.2",
  route_table: "spokes", subnets: ["10.1.0.0/24"], router: `${net}.router`,
  lines: [`${net} 10.1.0.0/24`, `vlan ${vlan}, router 10.255.0.2`, "route table spokes"],
});

const transitModel: DiagramModel = {
  network: "transit", type: "transit",
  groups: [{ id: "transit", lines: ["transit 10.255.0.0/24 on vmbr20"], zone: "transit" }],
  nodes: [
    node({ id: "up", kind: "upstream", lines: ["home 192.168.1.0/24 on vmbr0", "gateway 192.168.1.1"], network: "home" }),
    node({ id: "h_tgw", kind: "host", group: "transit", name: "tgw", type: "transit_gateway", host: "transit.tgw",
           lines: ["tgw, VM 130", "transit_gateway, 192.168.1.30"] }),
    attachment("lab", 101), attachment("build", 102), attachment("shared", 103),
  ],
  edges: [
    { from: "up", to: "h_tgw", kind: "link", lines: ["ens18 management 192.168.1.30"] },
    { from: "h_tgw", to: "att_lab", kind: "link", lines: ["tgw101 vlan 101"] },
    { from: "h_tgw", to: "att_build", kind: "link", lines: ["tgw102 vlan 102"] },
    { from: "h_tgw", to: "att_shared", kind: "link", lines: ["tgw103 vlan 103"] },
    { from: "att_lab", to: "att_shared", kind: "flow", lines: ["table spokes: 10.4.0.0/24"] },
  ],
  pending: [],
};

const spokeModel: DiagramModel = {
  network: "lab", type: "isolated",
  groups: [{ id: "lan", lines: ["LAN 10.1.0.0/24 on vmbr1"] }],
  nodes: [
    node({ id: "up", kind: "upstream", lines: ["home 192.168.1.0/24 on vmbr0"], network: "home" }),
    node({ id: "h_router", kind: "router", name: "router", type: "router",
           lines: ["router, VM 113", "WAN 192.168.1.13", "LAN 10.1.0.1", "TRANSIT 10.255.0.2", "NAT, firewall, DHCP, DNS"],
           interfaces: [{ name: "ens18", role: "wan", ip: "192.168.1.13", bridge: "vmbr0" },
                        { name: "ens19", role: "lan", ip: "10.1.0.1", bridge: "vmbr1" },
                        { name: "ens21", role: "transit", ip: "10.255.0.2", bridge: "vmbr20", vlan: 101 }] }),
    node({ id: "h_web", kind: "host", group: "lan", name: "web", type: "webserver", host: "lab.web",
           lines: ["web, VM 120", "webserver, 10.1.0.20"] }),
    node({ id: "transit", kind: "transit", network: "transit", vlan: 101, link: "10.255.0.0/30", address: "10.255.0.2",
           route_table: "spokes", lines: ["transit gateway transit", "vlan 101, link 10.255.0.0/30", "route table spokes"] }),
    node({ id: "tr_shared_nats", kind: "transit_host", network: "shared", host: "shared.nats", name: "nats", type: "nats",
           ip: "10.4.0.12", vm_id: 402, lines: ["shared.nats", "nats, 10.4.0.12"] }),
  ],
  edges: [
    { from: "up", to: "h_router", kind: "link", lines: ["ens18 WAN 192.168.1.13"] },
    { from: "h_router", to: "lan", kind: "link", lines: ["ens19 LAN 10.1.0.1"] },
    { from: "h_router", to: "transit", kind: "link", lines: ["ens21 vlan 101 10.255.0.2"] },
    { from: "h_web", to: "tr_shared_nats", kind: "flow", lines: ["reach tcp 4222 through transit"] },
  ],
  pending: [],
};

describe("a transit network's layout", () => {
  const boxes = layout(transitModel);

  it("puts the upstream above the gateway's box, and the attachments in a row below it", () => {
    const up = boxes.get("up")!, group = boxes.get("transit")!, tgw = boxes.get("h_tgw")!;
    expect(up.y + up.h).toBeLessThan(group.y);
    expect(tgw.x).toBeGreaterThanOrEqual(group.x);
    expect(tgw.x + tgw.w).toBeLessThanOrEqual(group.x + group.w);
    const row = ["att_lab", "att_build", "att_shared"].map((id) => boxes.get(id)!);
    expect(new Set(row.map((b) => b.y)).size).toBe(1);
    expect(row[0].y).toBeGreaterThan(group.y + group.h);
    expect(row[0].x).toBeLessThan(row[1].x);
  });

  it("centres the gateway over its attachments", () => {
    const tgw = boxes.get("h_tgw")!;
    const row = ["att_lab", "att_shared"].map((id) => boxes.get(id)!);
    const middle = (row[0].x + row[1].x + row[1].w) / 2;
    expect(Math.abs(tgw.x + tgw.w / 2 - middle)).toBeLessThan(1);
  });

  it("cables the gateway's trunk to each attachment, and draws no bus", () => {
    const { ports, buses } = portsOf(transitModel, boxes);
    expect(buses).toEqual([]);
    expect(ports.find((p) => p.id === "h_tgw:out")).toMatchObject({ side: "bottom", zone: "transit", label: "ens19 trunk" });
    expect(ports.find((p) => p.id === "att_lab:nic")).toMatchObject({ side: "top", label: "vlan 101" });
    const links = networkTraces(transitModel, boxes).traces.filter((t) => t.kind === "link");
    expect(links.length).toBe(4);
  });
});

describe("an attached network", () => {
  const boxes = layout(spokeModel);

  it("puts the transit gateway and the hosts across it left of the upstream, on its row", () => {
    const up = boxes.get("up")!, transit = boxes.get("transit")!, across = boxes.get("tr_shared_nats")!;
    expect(transit.y).toBe(0);
    expect(across.y).toBe(0);
    expect(transit.x + transit.w).toBeLessThanOrEqual(up.x);
    expect(across.x + across.w).toBeLessThanOrEqual(transit.x);
  });

  it("gives the router a transit jack on top, cabled to the gateway, not its WAN", () => {
    const { ports } = portsOf(spokeModel, boxes);
    const jack = ports.find((p) => p.id === "h_router:transit")!;
    expect(jack).toMatchObject({ side: "top", zone: "transit", label: "ens21 TRANSIT" });
    const wan = ports.find((p) => p.id === "h_router:wan")!;
    expect(jack.x).toBeLessThan(wan.x);
    const link = networkTraces(spokeModel, boxes).traces.find((t) => t.kind === "link" && t.zone === "transit")!;
    const points = link.route.points;
    const ends = [points[0], points[points.length - 1]];
    expect(ends.some(([x, y]) => x === jack.x && y === jack.y)).toBe(true);
  });

  it("has no transit jack when the network isn't attached", () => {
    const alone = { ...spokeModel, nodes: spokeModel.nodes.filter((n) => n.kind !== "transit" && n.kind !== "transit_host"),
                    edges: spokeModel.edges.slice(0, 2) };
    expect(portsOf(alone, layout(alone)).ports.some((p) => p.role === "transit")).toBe(false);
  });
});

describe("zones and cards", () => {
  it("draws transit nodes, and a transit network's box, in the transit zone", () => {
    for (const n of [...transitModel.nodes.slice(1), ...spokeModel.nodes.slice(3)]) expect(zoneOf(n)).toBe("transit");
    expect(zoneOf(spokeModel.nodes[2])).toBe("lan");
  });

  it("shows the router's transit address with its others", () => {
    expect(cardOf(spokeModel.nodes[1]).mono).toContain("TRANSIT 10.255.0.2");
  });

  it("names the gateway and an attachment by their networks", () => {
    expect(cardOf(spokeModel.nodes[3])).toMatchObject({ name: "transit", type: "transit gateway", mono: ["10.255.0.0/30"] });
    expect(cardOf(transitModel.nodes[2])).toMatchObject({ name: "lab", type: "attached", mono: ["10.1.0.0/24"] });
    expect(cardOf(spokeModel.nodes[4]).mono).toEqual(["10.4.0.12"]);
  });
});

describe("Transit access", () => {
  const data = { network: { name: "lab", type: "isolated", upstream: "home" },
                 hosts: [{ name: "router", type: "router" }, { name: "web", type: "webserver", ip: "10.1.0.20" }] };

  it("is labelled", () => {
    expect(itemLabel({ kind: "transit_reach" })).toBe("Transit access");
  });

  it("goes on a host of an attached network", () => {
    const targets = targetsFor({ kind: "transit_reach" }, spokeModel, data);
    expect(targets).toEqual([{ id: "h_web", label: "web", ok: true, zone: "lan", host: "web" }]);
  });

  it("isn't for a network that isn't attached", () => {
    const alone = { ...spokeModel, nodes: spokeModel.nodes.filter((n) => n.kind !== "transit") };
    expect(targetsFor({ kind: "transit_reach" }, alone, data)[0]).toMatchObject({
      ok: false, why: "This network isn't attached to a transit gateway" });
  });

  it("adds the reach: entry and the use together", () => {
    const target = { id: "h_web", label: "web", ok: true, host: "web" };
    expect(changesFor({ kind: "transit_reach" }, target, { host: "shared.nats", port: "4222", proto: "tcp" }, data)).toEqual([
      { op: "append", path: ["hosts", 1, "reach"], value: { host: "shared.nats", port: 4222 } },
      { op: "append", path: ["hosts", 1, "uses"], value: { host: "shared.nats", port: 4222 } },
    ]);
    expect(changesFor({ kind: "transit_reach" }, target, { host: "shared.dns", port: "53", proto: "udp" }, data)[0]).toEqual(
      { op: "append", path: ["hosts", 1, "reach"], value: { host: "shared.dns", port: 53, proto: "udp" } });
  });

  it("offers the other attached networks' hosts, without routers, OpenBao or the gateway", () => {
    const overview = { networks: [
      { name: "lab", transit: "transit", hosts: [{ name: "web", type: "webserver", ip: "10.1.0.20" }] },
      { name: "shared", transit: "transit", hosts: [{ name: "router", type: "router" }, { name: "nats", type: "nats", ip: "10.4.0.12" },
                                                    { name: "openbao", type: "openbao" }] },
      { name: "other", transit: "elsewhere", hosts: [{ name: "x", type: "webserver" }] },
      { name: "transit", transit: null, hosts: [{ name: "tgw", type: "transit_gateway" }] },
    ] } as unknown as Overview;
    expect(transitTargets(overview, "lab", "transit")).toEqual([{ id: "shared.nats", label: "shared.nats (nats, 10.4.0.12)" }]);
  });
});
