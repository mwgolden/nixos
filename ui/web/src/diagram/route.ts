// Cables as circuit-board traces (docs/plans/completed/NETWORK-MAP-LOOK.md 2.3):
// straight runs, right-angle bends with rounded corners, parallel lanes.
// Pure functions, no DOM, like layout.ts.
//
// The layout is tiered, so a channel router is enough. A wire leaves its
// upper end going down, runs across in a lane of the channel between the
// two tiers, then drops into its lower end. Wires whose channels overlap
// share it and get a lane each, given out by x so parallel wires don't
// cross needlessly. A wire with a pinned end, or whose ends don't face
// each other across a gap, falls back to a plain elbow: always valid, if
// not tidy (Re-layout puts the tiers back).

export type Point = [number, number];

/** One end of a wire: where it is and which way it leaves: "down" from a bottom edge, "up" from a top one. */
export interface End { x: number; y: number; dir: "up" | "down" }

export interface Wire {
  id: string;
  a: End;
  b: End;
  /** Where its lane may run, top to bottom; by default the gap between its ends, less the stubs. */
  band?: [number, number];
  /** An end is on a pinned (dragged) node: use the elbow. */
  pinned?: boolean;
}

export interface Route {
  id: string;
  points: Point[]; // from a to b; consecutive points share an x or a y
  /** The y of its lane, when it has one. */
  lane?: number;
  /** Routed with the elbow fallback. */
  fallback: boolean;
}

/** How far a wire runs straight out of a port before it may turn. */
export const STUB = 10;
/** The space between parallel lanes. */
export const LANE_GAP = 8;
/** Corner radius. */
export const CORNER_R = 8;

interface Norm { wire: Wire; top: End; bottom: End; flipped: boolean; band: [number, number] }

/** Routes every wire. Wires keep the order and ids they came in with. */
export function route(wires: Wire[]): Map<string, Route> {
  const out = new Map<string, Route>();
  const channel: Norm[] = [];

  for (const w of wires) {
    const flipped = w.a.y > w.b.y;
    const top = flipped ? w.b : w.a;
    const bottom = flipped ? w.a : w.b;
    const band: [number, number] = w.band ?? [top.y + STUB, bottom.y - STUB];
    const faces = top.dir === "down" && bottom.dir === "up";
    const fits = band[1] >= band[0] && band[0] >= top.y && band[1] <= bottom.y;
    if (w.pinned || !faces || !fits) {
      out.set(w.id, { id: w.id, points: elbow(w.a, w.b), fallback: true });
    } else if (Math.abs(top.x - bottom.x) < 0.5) {
      out.set(w.id, { id: w.id, points: [[w.a.x, w.a.y], [w.b.x, w.b.y]], fallback: false });
    } else {
      channel.push({ wire: w, top, bottom, flipped, band });
    }
  }

  for (const group of channels(channel)) {
    const ys = lanes(group);
    group.forEach((n, i) => out.set(n.wire.id, zRoute(n, ys[i])));
  }
  separate([...out.values()].filter((r) => r.lane !== undefined), channel);

  // Back in the order given.
  return new Map(wires.map((w) => [w.id, out.get(w.id)!]));
}

/** Groups wires whose bands overlap by at least LANE_GAP, so they share a channel: greedily, by band top. */
function channels(ns: Norm[]): Norm[][] {
  const sorted = [...ns].sort((p, q) => p.band[0] - q.band[0] || p.band[1] - q.band[1]);
  const groups: { band: [number, number]; members: Norm[] }[] = [];
  for (const n of sorted) {
    // Share a channel only with room for a lane between them; bands that just touch stay apart.
    const g = groups.find((c) => Math.min(c.band[1], n.band[1]) - Math.max(c.band[0], n.band[0]) >= LANE_GAP);
    if (g) {
      g.band = [Math.max(g.band[0], n.band[0]), Math.min(g.band[1], n.band[1])];
      g.members.push(n);
    } else {
      groups.push({ band: [n.band[0], n.band[1]], members: [n] });
    }
  }
  return groups.map((g) => g.members);
}

/**
 * Lane ys for wires sharing a channel, in the members' order. Wires heading
 * right take lower lanes the further left they start, wires heading left the
 * further right they start: then wires going the same way never cross.
 */
function lanes(group: Norm[]): number[] {
  const band: [number, number] = [Math.max(...group.map((n) => n.band[0])), Math.min(...group.map((n) => n.band[1]))];
  const right = (n: Norm) => n.bottom.x > n.top.x;
  const order = [...group].sort((p, q) => {
    if (right(p) !== right(q)) return right(p) ? -1 : 1; // right-going lanes above left-going ones
    return right(p) ? q.top.x - p.top.x : p.top.x - q.top.x;
  });
  const span = band[1] - band[0];
  const gap = order.length > 1 ? Math.min(LANE_GAP, span / (order.length - 1)) : 0;
  const first = (band[0] + band[1]) / 2 - (gap * (order.length - 1)) / 2;
  const at = new Map(order.map((n, i) => [n, first + i * gap]));
  return group.map((n) => at.get(n)!);
}

function zRoute(n: Norm, lane: number): Route {
  const y = Math.round(lane * 2) / 2;
  const pts: Point[] = [[n.top.x, n.top.y], [n.top.x, y], [n.bottom.x, y], [n.bottom.x, n.bottom.y]];
  if (n.flipped) pts.reverse();
  return { id: n.wire.id, points: pts, lane: y, fallback: false };
}

/** A three-segment elbow between any two ends, turning halfway between them. */
function elbow(a: End, b: End): Point[] {
  if (Math.abs(a.x - b.x) < 0.5) return [[a.x, a.y], [b.x, b.y]];
  const m = Math.round((a.y + b.y) / 2);
  return [[a.x, a.y], [a.x, m], [b.x, m], [b.x, b.y]];
}

/**
 * Lanes of different channels can still meet, where the channels' bands
 * overlap a little. Moves a later wire's lane by LANE_GAP within its band
 * until no two lanes sharing x share a y.
 */
function separate(routes: Route[], ns: Norm[]) {
  const band = new Map(ns.map((n) => [n.wire.id, n.band]));
  const span = (r: Route) => {
    const xs = r.points.map((p) => p[0]);
    return [Math.min(...xs), Math.max(...xs)];
  };
  const clash = (r: Route, s: Route) => {
    const [a0, a1] = span(r);
    const [b0, b1] = span(s);
    return a0 < b1 && b0 < a1 && Math.abs(r.lane! - s.lane!) < LANE_GAP / 2;
  };
  for (let i = 0; i < routes.length; i++) {
    for (let tries = 0; tries < 8 && routes.slice(0, i).some((s) => clash(routes[i], s)); tries++) {
      const r = routes[i];
      const [lo, hi] = band.get(r.id)!;
      const step = tries % 2 ? -LANE_GAP * Math.ceil(tries / 2) : LANE_GAP * Math.ceil((tries + 1) / 2);
      const y = Math.min(hi, Math.max(lo, r.lane! + step));
      r.points = r.points.map((p, k) => (k === 1 || k === 2 ? [p[0], y] : p));
      r.lane = y;
    }
  }
}

/** An SVG path along points, with each corner rounded (radius r, less where a segment is short). */
export function pathOf(points: Point[], r = CORNER_R): string {
  const pts = simplify(points);
  if (pts.length < 2) return "";
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 1; i < pts.length - 1; i++) {
    const [px, py] = pts[i - 1];
    const [cx, cy] = pts[i];
    const [nx, ny] = pts[i + 1];
    const inLen = Math.hypot(cx - px, cy - py);
    const outLen = Math.hypot(nx - cx, ny - cy);
    const k = Math.min(r, inLen / 2, outLen / 2);
    const ax = cx - ((cx - px) / inLen) * k;
    const ay = cy - ((cy - py) / inLen) * k;
    const bx = cx + ((nx - cx) / outLen) * k;
    const by = cy + ((ny - cy) / outLen) * k;
    d += ` L${round(ax)},${round(ay)} Q${cx},${cy} ${round(bx)},${round(by)}`;
  }
  const [lx, ly] = pts[pts.length - 1];
  return `${d} L${lx},${ly}`;
}

const round = (v: number) => Math.round(v * 10) / 10;

/** Points without repeats or points in the middle of a straight run. */
export function simplify(points: Point[]): Point[] {
  const out: Point[] = [];
  for (const p of points) {
    const last = out[out.length - 1];
    if (last && last[0] === p[0] && last[1] === p[1]) continue;
    const prev = out[out.length - 2];
    if (prev && last && ((prev[0] === last[0] && last[0] === p[0]) || (prev[1] === last[1] && last[1] === p[1]))) out[out.length - 1] = p;
    else out.push(p);
  }
  return out;
}

/** The longest segment of a route, where its label goes (M2.5). */
export function longestSegment(points: Point[]): [Point, Point] | null {
  let best: [Point, Point] | null = null;
  let len = -1;
  for (let i = 1; i < points.length; i++) {
    const l = Math.abs(points[i][0] - points[i - 1][0]) + Math.abs(points[i][1] - points[i - 1][1]);
    if (l > len) { len = l; best = [points[i - 1], points[i]]; }
  }
  return best;
}
