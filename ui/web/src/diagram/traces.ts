// The network's links as traces between ports (docs/plans/NETWORK-MAP-LOOK.md
// 2.3): upstream → the router's WAN jack, the router's LAN and DMZ jacks →
// their group's bus, and a drop from each bus to each host's jack. On a home
// network the gateway feeds the bus. Pure functions, no DOM: ports and buses
// come from layout.ts, the paths from route.ts.

import type { DiagramModel } from "../api";
import type { Zone } from "./card";
import { portsOf, type Box, type Bus, type Port } from "./layout";
import { route, STUB, type Route, type Wire } from "./route";

export interface Trace {
  id: string;
  edge: number; // the model edge it draws, for hover and labels
  zone: Zone;
  /** For a drop: the node it feeds, so hovering that node lights it. */
  node?: string;
  route: Route;
}

export interface Traces {
  traces: Trace[];
  buses: (Bus & { edge: number })[]; // trimmed to the drops and the feed
  ports: Port[];
}

/** Room either side of a card for a drop to pass it. */
const CLEAR = 4;

/**
 * Traces for every link edge. pinned: the nodes dragged by hand, whose
 * traces fall back to the elbow.
 */
export function linkTraces(model: DiagramModel, boxes: Map<string, Box>, pinned: Set<string> = new Set()): Traces {
  const { ports, buses } = portsOf(model, boxes);
  const port = new Map(ports.map((p) => [p.id, p]));
  const portsOn = (node: string) => ports.filter((p) => p.node === node);
  const groupIds = new Set(model.groups.map((g) => g.id));
  const wires: (Wire & { edge: number; zone: Zone; node?: string })[] = [];
  const end = (p: Port) => ({ x: p.x, y: p.y, dir: p.side === "top" ? ("up" as const) : ("down" as const) });

  // Which edge each group's bus draws (router → group), and each home host's drop (gateway → host).
  const busEdge = new Map<string, number>();
  const dropEdge = new Map<string, number>();
  model.edges.forEach((e, i) => {
    if (e.kind !== "link") return;
    if (groupIds.has(e.to)) { busEdge.set(e.to, i); return; }
    const from = model.nodes.find((n) => n.id === e.from);
    if (from?.kind === "gateway") { dropEdge.set(e.to, i); return; }
    // Node to node (upstream → router): the facing ports.
    const a = boxes.get(e.from);
    const b = boxes.get(e.to);
    if (!a || !b) return;
    const below = b.y > a.y;
    const pa = portsOn(e.from).find((p) => p.side === (below ? "bottom" : "top"));
    const pb = portsOn(e.to).find((p) => p.side === (below ? "top" : "bottom"));
    if (!pa || !pb) return;
    wires.push({ id: `link${i}`, a: end(pa), b: end(pb), edge: i, zone: pb.zone === "upstream" || pa.zone === "upstream" ? "upstream" : pb.zone,
                 pinned: pinned.has(e.from) || pinned.has(e.to) });
  });

  const outBuses: Traces["buses"] = [];
  for (const bus of buses) {
    const g = boxes.get(bus.group);
    const feed = bus.feed ? port.get(bus.feed) : undefined;
    if (!g) continue;
    const xs: number[] = [];
    const edge = busEdge.get(bus.group) ?? -1;

    // The feed: from the router's jack into the group, onto the bus.
    if (feed) {
      const fx = clamp(feed.x, bus.x1, bus.x2);
      xs.push(fx);
      const inside = feed.y > g.y; // the home gateway sits inside its group, above the bus
      wires.push({
        id: `feed:${bus.group}`, a: end(feed), b: { x: fx, y: bus.y, dir: "up" }, edge: inside ? -1 : edge, zone: bus.zone,
        band: inside ? undefined : [feed.y + STUB, g.y - STUB], pinned: pinned.has(feed.node),
      });
    }

    // A drop to each node in the group with a jack.
    const members = model.nodes.filter((n) => n.group === bus.group && port.has(`${n.id}:nic`));
    for (const n of members) {
      const nic = port.get(`${n.id}:nic`)!;
      const others = model.nodes.filter((m) => m !== n && boxes.has(m.id)).map((m) => boxes.get(m.id)!);
      const { x, band } = dropPath(nic, bus.y, others);
      const sx = clamp(x, bus.x1, bus.x2);
      xs.push(sx);
      wires.push({
        id: `drop:${n.id}`, a: { x: sx, y: bus.y, dir: "down" }, b: end(nic),
        edge: dropEdge.get(n.id) ?? edge, zone: bus.zone, node: n.id, band, pinned: pinned.has(n.id),
      });
    }
    if (xs.length) outBuses.push({ ...bus, x1: Math.min(...xs), x2: Math.max(...xs), edge });
  }

  const routes = route(wires);
  return {
    traces: wires.map((w) => ({ id: w.id, edge: w.edge, zone: w.zone, node: w.node, route: routes.get(w.id)! })),
    buses: outBuses,
    ports,
  };
}

/**
 * Where a drop leaves the bus to reach a jack. Straight down when nothing is
 * in the way; otherwise from the nearest gap beside the cards in between,
 * turning in the space above the jack's row.
 */
function dropPath(nic: Port, busY: number, others: Box[]): { x: number; band?: [number, number] } {
  const between = (b: Box) => b.y < nic.y && b.y + b.h > busY;
  const blocks = (x: number, b: Box) => x > b.x - CLEAR && x < b.x + b.w + CLEAR;
  const inWay = others.filter((b) => between(b) && blocks(nic.x, b));
  if (!inWay.length) return { x: nic.x };
  const top = Math.max(...inWay.map((b) => b.y + b.h));
  const above = others.filter((b) => b.y < top && b.y + b.h > busY);
  // Candidates: just beside each card in the way, clear of every card above the turn.
  const candidates = above.flatMap((b) => [b.x - CLEAR * 3, b.x + b.w + CLEAR * 3])
    .filter((x) => !above.some((b) => blocks(x, b)))
    .sort((p, q) => Math.abs(p - nic.x) - Math.abs(q - nic.x));
  const x = candidates[0] ?? nic.x;
  return { x, band: [top + CLEAR, nic.y - STUB] };
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
