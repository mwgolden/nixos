// The network's links as traces between ports (docs/plans/completed/NETWORK-MAP-LOOK.md
// 2.3): upstream → the router's WAN jack, the router's LAN and DMZ jacks →
// their group's bus, and a drop from each bus to each host's jack. On a home
// network the gateway feeds the bus. Pure functions, no DOM: ports and buses
// come from layout.ts, the paths from route.ts.
//
// The other edges (flow, blocked, uses, and the VPN's) are traces too, routed
// in the same pass so lanes never overlap. Their ends sit in slots along the
// facing edges, clear of the jacks. One whose ends are above and below the
// router goes through it: in at its top, out at its bottom. Ends on the same
// tier (DMZ → LAN, the VPN → the router) leave from the cards' sides. At
// levels 1 and 2 edges of a kind between the same pair are merged.

import type { DiagramEdge, DiagramModel } from "../api";
import type { Level, Zone } from "./card";
import { portsOf, type Box, type Bus, type Port } from "./layout";
import { route, STUB, type End, type Point, type Route, type Wire } from "./route";

export interface Trace {
  id: string;
  edge: number; // the first model edge it draws, for hover and labels (-1: none)
  edges: number[]; // every model edge it draws (more than one when merged)
  kind: DiagramEdge["kind"];
  zone: Zone;
  /** A VPN edge: drawn dotted. */
  vpn?: boolean;
  /** The last piece of its edge, which carries the arrow or cross. */
  last: boolean;
  /** For a drop: the node it feeds, so hovering that node lights it. */
  node?: string;
  /** For a bus's feed: its group, so hovering any host in it lights the path to the router. */
  group?: string;
  route: Route;
}

export interface TraceOptions {
  pinned?: Set<string>; // nodes dragged by hand: their traces fall back to the elbow
  level?: Level; // below 3, edges of a kind between the same pair are merged
  uses?: boolean; // draw uses: edges (the Uses toggle)
}

export interface Traces {
  traces: Trace[];
  buses: (Bus & { edge: number; edges: number[] })[]; // trimmed to the drops and the feed; edges: every link it carries
  ports: Port[];
}

/** Room either side of a card for a drop to pass it. */
const CLEAR = 4;

type TWire = Wire & { edge: number; edges: number[]; kind: DiagramEdge["kind"]; zone: Zone; node?: string; group?: string; vpn?: boolean; last: boolean };

/** Traces for every edge of the model, links and the rest. */
export function networkTraces(model: DiagramModel, boxes: Map<string, Box>, opts: TraceOptions = {}): Traces {
  const pinned = opts.pinned ?? new Set<string>();
  const { ports, buses } = portsOf(model, boxes);
  const port = new Map(ports.map((p) => [p.id, p]));
  const portsOn = (node: string) => ports.filter((p) => p.node === node);
  const groupIds = new Set(model.groups.map((g) => g.id));
  const wires: TWire[] = [];
  const link = { kind: "link" as const, last: true };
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
    // A router has two jacks on top: its transit jack goes to the transit gateway, its WAN to the upstream.
    const kindOf = (id: string) => model.nodes.find((n) => n.id === id)?.kind;
    const facing = (node: string, side: Port["side"], other: string) => {
      const on = portsOn(node).filter((p) => p.side === side);
      return on.find((p) => (p.role === "transit") === (kindOf(other) === "transit")) ?? on[0];
    };
    const pa = facing(e.from, below ? "bottom" : "top", e.to);
    const pb = facing(e.to, below ? "top" : "bottom", e.from);
    if (!pa || !pb) return;
    wires.push({ id: `link${i}`, a: end(pa), b: end(pb), edge: i, edges: [i], ...link,
                 zone: pb.zone === "upstream" || pa.zone === "upstream" ? "upstream" : pb.zone, pinned: pinned.has(e.from) || pinned.has(e.to) });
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
        id: `feed:${bus.group}`, a: end(feed), b: { x: fx, y: bus.y, dir: "up" }, edge: inside ? -1 : edge, edges: inside ? [] : [edge], ...link, zone: bus.zone, group: bus.group,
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
      const de = dropEdge.get(n.id) ?? edge;
      wires.push({
        id: `drop:${n.id}`, a: { x: sx, y: bus.y, dir: "down" }, b: end(nic),
        edge: de, edges: de >= 0 ? [de] : [], ...link, zone: bus.zone, node: n.id, band, pinned: pinned.has(n.id),
      });
    }
    // A home network's bus carries each gateway → host link; an isolated network's, the router → group link.
    const carried = edge >= 0 ? [edge] : members.map((m) => dropEdge.get(m.id)).filter((i): i is number => i !== undefined);
    if (xs.length) outBuses.push({ ...bus, x1: Math.min(...xs), x2: Math.max(...xs), edge, edges: carried });
  }

  const sideRoutes = flowWires(model, boxes, ports, buses, opts, wires);
  const routes = route(wires);
  const traces: Trace[] = wires.map((w) => ({
    id: w.id, edge: w.edge, edges: w.edges, kind: w.kind, zone: w.zone, vpn: w.vpn, last: w.last, node: w.node, group: w.group, route: routes.get(w.id)!,
  }));
  return { traces: [...traces, ...sideRoutes], buses: outBuses, ports };
}

/** Space between flow ends along an edge, and the room kept clear around a jack. */
const SLOT = 10;
const JACK_CLEAR = 14;

/**
 * Adds a wire to wires for each flow, blocked and uses edge that runs between
 * tiers, and returns the traces of those on one tier, which run sideways and
 * are routed here.
 */
function flowWires(model: DiagramModel, boxes: Map<string, Box>, ports: Port[], buses: Bus[], opts: TraceOptions, wires: TWire[]): Trace[] {
  const pinned = opts.pinned ?? new Set<string>();
  const router = model.nodes.find((n) => n.kind === "router" && n.group === null);
  const rb = router && boxes.get(router.id);
  const vpnId = model.nodes.find((n) => n.kind === "vpn")?.id;

  // The edges to draw, merged by kind and pair below level 3.
  const merged = new Map<string, number[]>();
  model.edges.forEach((e, i) => {
    if (e.kind === "link" || (e.kind === "uses" && !opts.uses) || !boxes.has(e.from) || !boxes.has(e.to)) return;
    const key = (opts.level ?? 3) < 3 ? `${e.kind}|${e.from}|${e.to}` : `${i}`;
    merged.set(key, [...(merged.get(key) ?? []), i]);
  });

  // Each piece of an edge between tiers: from box to box, with its slot ends to fill in.
  interface Piece { id: string; edges: number[]; kind: DiagramEdge["kind"]; from: string; to: string; last: boolean; vpn: boolean; a?: End; b?: End }
  const pieces: Piece[] = [];
  const sideways: { id: string; edges: number[]; kind: DiagramEdge["kind"]; from: string; to: string; vpn: boolean }[] = [];
  for (const [key, edges] of merged) {
    const e = model.edges[edges[0]];
    const a = boxes.get(e.from)!;
    const b = boxes.get(e.to)!;
    const vpn = e.from === vpnId || e.to === vpnId;
    const id = `flow:${key}`;
    if (!apart(a, b)) { sideways.push({ id, edges, kind: e.kind, from: e.from, to: e.to, vpn }); continue; }
    const upper = a.y < b.y ? a : b;
    const lower = a.y < b.y ? b : a;
    const through = router && rb && e.from !== router.id && e.to !== router.id
      && rb.y > upper.y + upper.h && rb.y + rb.h < lower.y;
    if (through) {
      pieces.push({ id: `${id}:1`, edges, kind: e.kind, from: e.from, to: router!.id, last: false, vpn });
      pieces.push({ id: `${id}:2`, edges, kind: e.kind, from: router!.id, to: e.to, last: true, vpn });
    } else {
      pieces.push({ id, edges, kind: e.kind, from: e.from, to: e.to, last: true, vpn });
    }
  }

  // Slots: every piece end on a box's top or bottom edge, spread along it clear of the jacks and the bus feed.
  const sides = new Map<string, { piece: Piece; end: "a" | "b"; other: number }[]>();
  const centre = (id: string) => { const b = boxes.get(id)!; return b.x + b.w / 2; };
  for (const p of pieces) {
    const pa = boxes.get(p.from)!;
    const pb = boxes.get(p.to)!;
    const down = pa.y < pb.y;
    const add = (box: string, side: "top" | "bottom", end: "a" | "b", other: number) =>
      sides.set(`${box}|${side}`, [...(sides.get(`${box}|${side}`) ?? []), { piece: p, end, other }]);
    add(p.from, down ? "bottom" : "top", "a", centre(p.to));
    add(p.to, down ? "top" : "bottom", "b", centre(p.from));
  }
  for (const [key, ends] of sides) {
    const [box, side] = key.split("|") as [string, "top" | "bottom"];
    const b = boxes.get(box)!;
    const keep = [
      ...ports.filter((p) => p.node === box && p.side === side).map((p) => p.x),
      ...buses.filter((u) => u.group === box && side === "top" && u.feed).map((u) => {
        const f = ports.find((p) => p.id === u.feed);
        return f ? Math.min(u.x2, Math.max(u.x1, f.x)) : b.x + b.w / 2;
      }),
    ];
    const xs = slots(b, ends.length, ends.reduce((t, e) => t + e.other, 0) / ends.length, keep);
    [...ends].sort((p, q) => p.other - q.other).forEach((e, i) => {
      e.piece[e.end] = { x: xs[i], y: side === "top" ? b.y : b.y + b.h, dir: side === "top" ? "up" : "down" };
    });
  }
  for (const p of pieces) {
    wires.push({
      id: p.id, a: p.a!, b: p.b!, edge: p.edges[0], edges: p.edges, kind: p.kind, zone: "other", vpn: p.vpn, last: p.last,
      pinned: pinned.has(p.from) || pinned.has(p.to),
    });
  }

  // Ends on one tier: from side to side, straight across where they overlap, else turning in the gap between them.
  const bySide = new Map<string, number>();
  return sideways.map((f) => {
    const a = boxes.get(f.from)!;
    const b = boxes.get(f.to)!;
    const right = b.x + b.w / 2 > a.x + a.w / 2;
    const pairKey = [f.from, f.to].sort().join("|");
    const k = bySide.get(pairKey) ?? 0;
    bySide.set(pairKey, k + 1);
    const offset = (k % 2 ? 1 : -1) * Math.ceil(k / 2) * SLOT;
    const ax = right ? a.x + a.w : a.x;
    const bx = right ? b.x : b.x + b.w;
    const lo = Math.max(a.y, b.y);
    const hi = Math.min(a.y + a.h, b.y + b.h);
    let points: Point[];
    if (hi - lo >= 2 * SLOT) {
      const y = Math.round((lo + hi) / 2 + offset);
      points = [[ax, y], [bx, y]];
    } else {
      const ay = Math.round(a.y + a.h / 2 + offset);
      const by = Math.round(b.y + b.h / 2 + offset);
      const mx = Math.round((ax + bx) / 2);
      points = [[ax, ay], [mx, ay], [mx, by], [bx, by]];
    }
    return { id: f.id, edge: f.edges[0], edges: f.edges, kind: f.kind, zone: "other" as Zone, vpn: f.vpn, last: true,
             route: { id: f.id, points, fallback: false } };
  });
}

/** Are the boxes on different tiers, one wholly above the other with room between? */
const apart = (a: Box, b: Box) => a.y + a.h + 2 * STUB <= b.y || b.y + b.h + 2 * STUB <= a.y;

/**
 * n x positions along a box's edge, SLOT apart, as near as they can be to
 * prefer and clear of the keep xs (jacks): the slots nearest prefer are
 * taken, then put in order.
 */
export function slots(b: Box, n: number, prefer: number, keep: number[]): number[] {
  const lo = b.x + 16;
  const hi = b.x + b.w - 16;
  const free: number[] = [];
  for (let x = lo; x <= hi; x += SLOT / 2) if (!keep.some((k) => Math.abs(k - x) < JACK_CLEAR)) free.push(x);
  if (!free.length) return Array.from({ length: n }, () => Math.round(b.x + b.w / 2));
  const chosen: number[] = [];
  for (const x of [...free].sort((p, q) => Math.abs(p - prefer) - Math.abs(q - prefer))) {
    if (chosen.length === n) break;
    if (chosen.every((c) => Math.abs(c - x) >= SLOT)) chosen.push(x);
  }
  while (chosen.length < n) chosen.push(chosen[chosen.length - 1] ?? free[0]); // more ends than room: share
  return chosen.sort((p, q) => p - q).map(Math.round);
}

/** The links only: networkTraces without the other edges. */
export function linkTraces(model: DiagramModel, boxes: Map<string, Box>, pinned: Set<string> = new Set()): Traces {
  const all = networkTraces(model, boxes, { pinned });
  return { ...all, traces: all.traces.filter((t) => t.kind === "link") };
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
