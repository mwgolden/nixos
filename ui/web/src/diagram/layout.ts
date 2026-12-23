// Where each node and group of network_diagram_model goes. Pure functions,
// no DOM. The layout is fixed rather than computed, because every network
// has the same shape: the upstream network (and the hosts on it that
// upstream rules reach, beside it), the router, then the LAN and DMZ with
// their hosts. A home network is one box with its gateway, hosts
// and the routers of isolated networks on it.

import type { DiagramEdge, DiagramModel, DiagramNode } from "../api";
import { cardHeight, cardOf, type Level } from "./card";

export { LINE_H } from "./card";
export const NODE_W = 230;
const GAP_X = 24;
const GAP_Y = 28;
const PAD = 18;
const GROUP_HEAD = 50;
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

  const up = loose("upstream");
  const router = loose("router");
  const vpn = loose("vpn");
  const ca = loose("ca");
  // Hosts on the upstream network that hosts here may reach.
  const reached = model.nodes.filter((n) => n.kind === "upstream_host");
  const top = Math.max(up ? nodeHeight(up) : 0, ...reached.map(nodeHeight));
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
