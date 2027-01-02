// Where each node and group of network_diagram_model goes. Pure functions,
// no DOM. The layout is fixed rather than computed, because every network
// has the same shape: the upstream network (and the hosts on it that
// upstream rules reach, beside it), the router, then the LAN and DMZ with
// their hosts. A home network is one box with its gateway, hosts
// and the routers of isolated networks on it. A transit network is its
// upstream, its gateway in a box, and a row of the networks attached to it
// (docs/plans/completed/TRANSIT-GATEWAY.md); an attached network has its transit
// gateway, and the hosts across it, left of its upstream.
//
// portsOf gives the jacks cables end at (docs/plans/completed/NETWORK-MAP-LOOK.md 2.3):
// the router's interfaces, each host's NIC, and each group's bus.

import type { DiagramEdge, DiagramModel, DiagramNode } from "../api";
import { cardHeight, cardOf, zoneOf, type Level, type Zone } from "./card";

export { LINE_H } from "./card";
export const NODE_W = 230;
const GAP_X = 24;
const GAP_Y = 28;
const PAD = 18;
const GROUP_HEAD = 62; // the title, its line, and the bus under them
/** A group's bus, from the group's top: under the title and its line, 12px above the first row. */
export const BUS_Y = GROUP_HEAD - 12;
const BUS_INSET = 8;
const ROW_GAP = 80;

export interface Box { x: number; y: number; w: number; h: number }
export type Side = "top" | "bottom" | "left" | "right";

/** Positions for every node and group, absolute, with the cards' heights at a level of detail. */
export function layout(model: DiagramModel, level: Level = 3): Map<string, Box> {
  // A node's height is its card's (card.ts), so the layout and the drawing agree.
  const nodeHeight = (n: DiagramNode) => cardHeight(cardOf(n), level);
  const boxes = new Map<string, Box>();
  const members = (g: string) => model.nodes.filter((n) => n.group === g);
  const loose = (kind: DiagramNode["kind"]) => model.nodes.find((n) => n.kind === kind && n.group === null);

  // A group's hosts go in a grid; the tallest node sets each row's height.
  function placeGroup(id: string, x: number, y: number, cols: number, first: DiagramNode[] = []) {
    const items = members(id).filter((n) => !first.includes(n));
    cols = Math.max(1, Math.min(cols, items.length || 1));
    const width = Math.max(cols * NODE_W + (cols - 1) * GAP_X, NODE_W) + 2 * PAD;
    let cy = y + GROUP_HEAD;
    for (const n of first) {
      boxes.set(n.id, { x: x + (width - NODE_W) / 2, y: cy, w: NODE_W, h: nodeHeight(n) });
      cy += nodeHeight(n) + GAP_Y + 12;
    }
    for (let r = 0; r * cols < items.length; r++) {
      const row = items.slice(r * cols, r * cols + cols);
      const rowW = row.length * NODE_W + (row.length - 1) * GAP_X;
      let cx = x + (width - rowW) / 2;
      const rowH = Math.max(...row.map(nodeHeight));
      for (const n of row) {
        boxes.set(n.id, { x: cx, y: cy, w: NODE_W, h: nodeHeight(n) });
        cx += NODE_W + GAP_X;
      }
      cy += rowH + GAP_Y;
    }
    const box = { x, y, w: width, h: cy - y - GAP_Y + PAD };
    boxes.set(id, box);
    return box;
  }

  if (model.type === "home") {
    const gw = model.nodes.find((n) => n.kind === "gateway");
    const count = members("net").length - (gw ? 1 : 0);
    placeGroup("net", 0, 0, count > 6 ? 4 : 3, gw ? [gw] : []);
    return boxes;
  }

  if (model.type === "transit") {
    const up = loose("upstream");
    const attached = model.nodes.filter((n) => n.kind === "attachment");
    const rowW = Math.max(attached.length * NODE_W + (attached.length - 1) * GAP_X, NODE_W);
    const upH = up ? nodeHeight(up) : 0;
    const box = placeGroup("transit", 0, upH + ROW_GAP, 1);
    const width = Math.max(rowW, box.w);
    // The gateway's box, centred over the row of attachments.
    const shift = (width - box.w) / 2;
    for (const id of ["transit", ...members("transit").map((n) => n.id)]) {
      const b = boxes.get(id)!;
      boxes.set(id, { ...b, x: b.x + shift });
    }
    if (up) boxes.set(up.id, { x: width / 2 - NODE_W / 2, y: 0, w: NODE_W, h: upH });
    const rowY = box.y + box.h + ROW_GAP;
    let x = (width - rowW) / 2;
    for (const n of attached) {
      boxes.set(n.id, { x, y: rowY, w: NODE_W, h: nodeHeight(n) });
      x += NODE_W + GAP_X;
    }
    return boxes;
  }

  const up = loose("upstream");
  const router = loose("router");
  const vpn = loose("vpn");
  const ca = loose("ca");
  // Hosts on the upstream network that hosts here may reach.
  const reached = model.nodes.filter((n) => n.kind === "upstream_host");
  // The transit gateway and the hosts across it, left of the upstream.
  const transit = loose("transit");
  const across = model.nodes.filter((n) => n.kind === "transit_host");
  const top = Math.max(up ? nodeHeight(up) : 0, ...reached.map(nodeHeight), ...across.map(nodeHeight),
                       transit ? nodeHeight(transit) : 0);
  const routerY = top + ROW_GAP;
  const routerH = router ? nodeHeight(router) : 0;
  const groupsY = routerY + routerH + ROW_GAP;

  const lan = placeGroup("lan", 0, groupsY, members("lan").length > 4 ? 3 : 2);
  let right = lan.x + lan.w;
  if (model.groups.some((g) => g.id === "dmz")) {
    const dmz = placeGroup("dmz", right + 60, groupsY, 2);
    right = dmz.x + dmz.w;
  }
  const mid = right / 2 - NODE_W / 2;
  if (up) boxes.set(up.id, { x: mid, y: 0, w: NODE_W, h: top });
  reached.forEach((n, i) => boxes.set(n.id, { x: mid + (i + 1) * (NODE_W + GAP_X), y: 0, w: NODE_W, h: nodeHeight(n) }));
  if (transit) boxes.set(transit.id, { x: mid - (NODE_W + GAP_X), y: 0, w: NODE_W, h: nodeHeight(transit) });
  across.forEach((n, i) => boxes.set(n.id, { x: mid - (i + 2) * (NODE_W + GAP_X), y: 0, w: NODE_W, h: nodeHeight(n) }));
  if (router) boxes.set(router.id, { x: mid, y: routerY, w: NODE_W, h: routerH });
  if (vpn) boxes.set(vpn.id, { x: mid - NODE_W - 80, y: routerY, w: NODE_W, h: nodeHeight(vpn) });
  if (ca) boxes.set(ca.id, { x: mid + NODE_W + 80, y: routerY, w: NODE_W, h: nodeHeight(ca) });
  return boxes;
}

/** The sides an edge leaves and arrives on: whichever face each other. */
export function sides(a: Box, b: Box): [Side, Side] {
  const ac = { x: a.x + a.w / 2, y: a.y + a.h / 2 };
  const bc = { x: b.x + b.w / 2, y: b.y + b.h / 2 };
  // One box inside the other (a host and its own group): go out the top.
  const inside = (o: Box, i: Box) => i.x >= o.x && i.y >= o.y && i.x + i.w <= o.x + o.w && i.y + i.h <= o.y + o.h;
  if (inside(a, b) || inside(b, a)) return ["top", "top"];
  const verticalGap = Math.max(b.y - (a.y + a.h), a.y - (b.y + b.h));
  if (verticalGap > 0 || Math.abs(bc.y - ac.y) > Math.abs(bc.x - ac.x)) {
    return bc.y > ac.y ? ["bottom", "top"] : ["top", "bottom"];
  }
  return bc.x > ac.x ? ["right", "left"] : ["left", "right"];
}

/** The middle of a box's side. */
export function anchor(b: Box, side: Side): [number, number] {
  switch (side) {
    case "top": return [b.x + b.w / 2, b.y];
    case "bottom": return [b.x + b.w / 2, b.y + b.h];
    case "left": return [b.x, b.y + b.h / 2];
    case "right": return [b.x + b.w, b.y + b.h / 2];
  }
}

/** The box around every box, or null when there are none. */
export function bounds(boxes: Iterable<Box>): Box | null {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const b of boxes) {
    x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y);
    x1 = Math.max(x1, b.x + b.w); y1 = Math.max(y1, b.y + b.h);
  }
  return x0 === Infinity ? null : { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

// Room the network's frame leaves around what it holds, and above it for its title.
export const FRAME_PAD = 24;
export const FRAME_HEAD = 40;

/** The frame around an isolated network's own parts (its router, VPN, CA, LAN and
 * DMZ), which opens the network's panel (parts.ts); null on other networks, whose
 * group is the network. The upstream and the hosts on other networks stay outside. */
export function networkFrame(model: DiagramModel, boxes: Map<string, Box>): Box | null {
  if (model.type !== "isolated") return null;
  const own = [...model.nodes.filter((n) => n.group === null && ["router", "vpn", "ca"].includes(n.kind)).map((n) => n.id),
               ...model.groups.map((g) => g.id)];
  const b = bounds(own.flatMap((id) => (boxes.has(id) ? [boxes.get(id)!] : [])));
  if (!b) return null;
  return { x: b.x - FRAME_PAD, y: b.y - FRAME_HEAD, w: b.w + 2 * FRAME_PAD, h: b.h + FRAME_HEAD + FRAME_PAD };
}

export const edgeLabel = (e: DiagramEdge) => e.lines.join(" · ");

export type Pins = Record<string, { x: number; y: number }>;

/** The layout with dragged nodes where they were left, and each group's box
 * grown or shrunk around its members wherever one of them was moved. */
export function applyPins(boxes: Map<string, Box>, model: DiagramModel, pins: Pins): Map<string, Box> {
  const ids = Object.keys(pins).filter((id) => boxes.has(id) && !model.groups.some((g) => g.id === id));
  if (!ids.length) return boxes;
  const out = new Map(boxes);
  for (const id of ids) out.set(id, { ...out.get(id)!, x: pins[id].x, y: pins[id].y });
  for (const g of model.groups) {
    const members = model.nodes.filter((n) => n.group === g.id && out.has(n.id));
    if (!members.some((n) => ids.includes(n.id))) continue;
    const b = bounds(members.map((n) => out.get(n.id)!))!;
    out.set(g.id, { x: b.x - PAD, y: b.y - GROUP_HEAD, w: Math.max(b.w, NODE_W) + 2 * PAD, h: b.h + GROUP_HEAD + PAD });
  }
  return out;
}

/** A jack on a card's top or bottom edge, where a cable ends. */
export interface Port {
  id: string; // `${node}:${role}`
  node: string;
  role: "wan" | "lan" | "dmz" | "transit" | "nic" | "out";
  side: "top" | "bottom";
  x: number;
  y: number;
  label: string; // "ens19 LAN", "ens18", "vmbr0"
  zone: Zone;
}

/** A group's bus: a horizontal line inside it that its hosts' jacks drop from, fed by a port. */
export interface Bus {
  group: string;
  zone: Zone;
  y: number;
  x1: number;
  x2: number;
  feed: string | null; // the id of the port feeding it
}

/** Hosts' NICs: ens18 on every VM (modules/network.nix.j2). */
export const HOST_NIC = "ens18";
type Role = "wan" | "lan" | "dmz" | "transit";
const ROLE_ZONE: Record<Role, Zone> = { wan: "upstream", lan: "lan", dmz: "dmz", transit: "transit" };

/**
 * The router's interface names: from its interfaces field, or in an older model from its link
 * edges' labels ("ens19 LAN 10.1.0.1"). A role without one is named by its role.
 */
function interfaceNames(model: DiagramModel, router: DiagramNode): Record<Role, string> {
  const names = { wan: "WAN", lan: "LAN", dmz: "DMZ", transit: "TRANSIT" };
  if (router.interfaces?.length) {
    for (const i of router.interfaces) names[i.role] = `${i.name} ${i.role.toUpperCase()}`;
    return names;
  }
  for (const e of model.edges) {
    if (e.kind !== "link" || (e.from !== router.id && e.to !== router.id)) continue;
    const m = e.lines[0]?.match(/^(\S+) (WAN|LAN|DMZ)\b/);
    if (m) names[m[2].toLowerCase() as "wan" | "lan" | "dmz"] = `${m[1]} ${m[2]}`;
  }
  return names;
}

/** Every port and bus for boxes (after pins), so cables follow a moved host. */
export function portsOf(model: DiagramModel, boxes: Map<string, Box>): { ports: Port[]; buses: Bus[] } {
  const ports: Port[] = [];
  const buses: Bus[] = [];
  const port = (n: DiagramNode, role: Port["role"], side: Port["side"], at: number, label: string, zone: Zone) => {
    const b = boxes.get(n.id);
    if (!b) return;
    ports.push({ id: `${n.id}:${role}`, node: n.id, role, side, x: Math.round(b.x + b.w * at), y: side === "top" ? b.y : b.y + b.h, label, zone });
  };

  const router = model.nodes.find((n) => n.kind === "router" && n.group === null);
  if (router) {
    const names = interfaceNames(model, router);
    const dmz = model.groups.some((g) => g.id === "dmz");
    port(router, "wan", "top", 0.5, names.wan, ROLE_ZONE.wan);
    // Up to the transit gateway, left of the upstream.
    if (model.nodes.some((n) => n.kind === "transit")) port(router, "transit", "top", 0.18, names.transit, ROLE_ZONE.transit);
    port(router, "lan", "bottom", dmz ? 1 / 3 : 0.5, names.lan, ROLE_ZONE.lan);
    if (dmz) port(router, "dmz", "bottom", 2 / 3, names.dmz, ROLE_ZONE.dmz);
  }
  for (const n of model.nodes) {
    if (n.kind === "host" || n.kind === "router_ref") port(n, "nic", "top", 0.5, HOST_NIC, zoneOf(n));
    // A transit gateway's trunk, down to the networks attached to it.
    if (n.kind === "host" && n.type === "transit_gateway") port(n, "out", "bottom", 0.5, "ens19 trunk", "transit");
    // The attached network's router, at its end of the link.
    if (n.kind === "attachment") port(n, "nic", "top", 0.5, n.vlan !== undefined ? `vlan ${n.vlan}` : "", "transit");
    // An attached network's gateway, down to the router's ens21.
    if (n.kind === "transit") port(n, "out", "bottom", 0.5, n.vlan !== undefined ? `vlan ${n.vlan}` : "", "transit");
    if (n.kind === "upstream") {
      // "home 192.168.1.0/24 on vmbr0": the cable leaves the upstream network on its bridge.
      const bridge = n.lines[0]?.match(/ on (\S+)$/)?.[1] ?? "";
      port(n, "out", "bottom", 0.5, bridge, "upstream");
    }
    if (n.kind === "gateway") port(n, "out", "bottom", 0.5, "LAN", "upstream");
  }

  for (const g of model.groups) {
    const b = boxes.get(g.id);
    // A transit network's box holds only its gateway, cabled node to node.
    if (!b || g.id === "transit") continue;
    const zone: Zone = g.id === "net" ? "upstream" : g.id === "dmz" ? "dmz" : "lan";
    let y = b.y + BUS_Y;
    let feed: string | null = router && (g.id === "lan" || g.id === "dmz") ? `${router.id}:${g.id}` : null;
    if (g.id === "net") {
      // A home network's bus runs between its gateway and the hosts below it.
      const gw = model.nodes.find((n) => n.kind === "gateway" && n.group === "net");
      const gb = gw && boxes.get(gw.id);
      const below = model.nodes
        .filter((n) => n.group === "net" && n !== gw && boxes.has(n.id))
        .map((n) => boxes.get(n.id)!.y)
        .filter((top) => gb && top > gb.y + gb.h);
      if (gb && below.length) y = Math.round((gb.y + gb.h + Math.min(...below)) / 2);
      feed = gw ? `${gw.id}:out` : null;
    }
    // Inset less than the cards, so a drop can run in the margin beside the first or last column.
    buses.push({ group: g.id, zone, y, x1: b.x + BUS_INSET, x2: b.x + b.w - BUS_INSET, feed });
  }
  return { ports, buses };
}
