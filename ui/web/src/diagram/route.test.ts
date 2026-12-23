// route.ts, with no DOM: orthogonal paths, separate lanes, the elbow fallback.

import { describe, expect, it } from "vitest";
import { CORNER_R, LANE_GAP, longestSegment, pathOf, route, simplify, STUB, type Point, type Route, type Wire } from "./route";

const down = (x: number, y: number) => ({ x, y, dir: "down" as const });
const up = (x: number, y: number) => ({ x, y, dir: "up" as const });

function orthogonal(r: Route) {
  for (let i = 1; i < r.points.length; i++) {
    const [a, b] = [r.points[i - 1], r.points[i]];
    expect(a[0] === b[0] || a[1] === b[1]).toBe(true);
  }
}
const ends = (r: Route, w: Wire) => {
  expect(r.points[0]).toEqual([w.a.x, w.a.y]);
  expect(r.points[r.points.length - 1]).toEqual([w.b.x, w.b.y]);
};
const horizontal = (r: Route): [Point, Point] | null => {
  for (let i = 1; i < r.points.length; i++) if (r.points[i - 1][1] === r.points[i][1]) return [r.points[i - 1], r.points[i]];
  return null;
};

/** Do two axis-aligned segments cross or touch (other than at a shared end)? */
function meet([a, b]: [Point, Point], [c, d]: [Point, Point]) {
  const [x0, x1] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])];
  const [y0, y1] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])];
  const [u0, u1] = [Math.min(c[0], d[0]), Math.max(c[0], d[0])];
  const [v0, v1] = [Math.min(c[1], d[1]), Math.max(c[1], d[1])];
  return x0 <= u1 && u0 <= x1 && y0 <= v1 && v0 <= y1;
}
const segments = (r: Route) => r.points.slice(1).map((p, i) => [r.points[i], p] as [Point, Point]);
const cross = (r: Route, s: Route) => segments(r).some((p) => segments(s).some((q) => meet(p, q)));

describe("route", () => {
  it("drops straight down when the ends line up", () => {
    const w: Wire = { id: "w", a: down(100, 0), b: up(100, 80) };
    expect(route([w]).get("w")!.points).toEqual([[100, 0], [100, 80]]);
  });

  it("runs a Z through a lane between the tiers", () => {
    const w: Wire = { id: "w", a: down(100, 0), b: up(300, 100) };
    const r = route([w]).get("w")!;
    orthogonal(r);
    ends(r, w);
    expect(r.fallback).toBe(false);
    expect(r.points).toHaveLength(4);
    expect(r.lane).toBeGreaterThanOrEqual(STUB);
    expect(r.lane).toBeLessThanOrEqual(100 - STUB);
  });

  it("keeps the order of a wire given bottom first", () => {
    const w: Wire = { id: "w", a: up(300, 100), b: down(100, 0) };
    const r = route([w]).get("w")!;
    ends(r, w);
    orthogonal(r);
    expect(r.fallback).toBe(false);
  });

  it("gives every wire in a channel its own lane, inside the channel", () => {
    const ws: Wire[] = Array.from({ length: 6 }, (_, i) => ({ id: `w${i}`, a: down(100 + i * 40, 0), b: up(600 - i * 30, 120) }));
    const rs = [...route(ws).values()];
    const ys = rs.map((r) => r.lane!);
    expect(new Set(ys).size).toBe(ys.length);
    for (const y of ys) {
      expect(y).toBeGreaterThanOrEqual(STUB);
      expect(y).toBeLessThanOrEqual(120 - STUB);
    }
    for (const r of rs) orthogonal(r);
  });

  it("spaces lanes LANE_GAP apart when there's room", () => {
    const ws: Wire[] = [0, 1, 2].map((i) => ({ id: `w${i}`, a: down(100 + i * 10, 0), b: up(400, 200 + i) }));
    const ys = [...route(ws).values()].map((r) => r.lane!).sort((p, q) => p - q);
    expect(ys[1] - ys[0]).toBeCloseTo(LANE_GAP, 0);
    expect(ys[2] - ys[1]).toBeCloseTo(LANE_GAP, 0);
  });

  it("orders lanes so wires heading the same way don't cross", () => {
    const right: Wire[] = [{ id: "r1", a: down(0, 0), b: up(200, 100) }, { id: "r2", a: down(50, 0), b: up(250, 100) },
                           { id: "r3", a: down(100, 0), b: up(300, 100) }];
    const left: Wire[] = [{ id: "l1", a: down(600, 0), b: up(400, 100) }, { id: "l2", a: down(650, 0), b: up(450, 100) }];
    for (const set of [right, left]) {
      const rs = [...route(set).values()];
      for (let i = 0; i < rs.length; i++) for (let j = i + 1; j < rs.length; j++) expect(cross(rs[i], rs[j])).toBe(false);
    }
  });

  it("never puts two lanes on the same y where they share x", () => {
    // Two channels whose bands overlap a little: the lanes still mustn't meet.
    const ws: Wire[] = [
      { id: "a", a: down(0, 0), b: up(300, 60) },
      { id: "b", a: down(50, 40), b: up(350, 140) },
      { id: "c", a: down(100, 0), b: up(400, 60) },
    ];
    const rs = [...route(ws).values()];
    for (let i = 0; i < rs.length; i++) {
      for (let j = i + 1; j < rs.length; j++) {
        const [p, q] = [horizontal(rs[i])!, horizontal(rs[j])!];
        const share = Math.max(Math.min(p[0][0], p[1][0]), Math.min(q[0][0], q[1][0])) < Math.min(Math.max(p[0][0], p[1][0]), Math.max(q[0][0], q[1][0]));
        if (share) expect(Math.abs(p[0][1] - q[0][1])).toBeGreaterThanOrEqual(LANE_GAP / 2);
      }
    }
  });

  it("keeps a lane inside the band it's given", () => {
    const w: Wire = { id: "w", a: down(0, 0), b: up(200, 300), band: [250, 290] };
    const r = route([w]).get("w")!;
    expect(r.lane).toBeGreaterThanOrEqual(250);
    expect(r.lane).toBeLessThanOrEqual(290);
  });

  it("falls back to an elbow for a pinned end", () => {
    const w: Wire = { id: "w", a: down(0, 0), b: up(200, 300), pinned: true };
    const r = route([w]).get("w")!;
    expect(r.fallback).toBe(true);
    orthogonal(r);
    ends(r, w);
    expect(r.points).toHaveLength(4);
  });

  it("falls back to a valid elbow when the ends don't face each other", () => {
    // A host dragged above the router it hangs from: its top jack faces away.
    const cases: Wire[] = [
      { id: "above", a: down(0, 200), b: up(300, 100) },
      { id: "same-side", a: down(0, 0), b: down(300, 200) },
      { id: "too-close", a: down(0, 0), b: up(300, 12) },
    ];
    for (const [id, r] of route(cases)) {
      const w = cases.find((c) => c.id === id)!;
      expect(r.fallback).toBe(true);
      orthogonal(r);
      ends(r, w);
    }
  });
});

describe("pathOf", () => {
  it("rounds each corner", () => {
    const d = pathOf([[0, 0], [0, 50], [100, 50], [100, 100]]);
    expect(d.match(/Q/g)).toHaveLength(2);
    expect(d.startsWith("M0,0 L0,42")).toBe(true); // CORNER_R before the corner
    expect(CORNER_R).toBe(8);
    expect(d.endsWith("L100,100")).toBe(true);
  });
  it("shrinks the radius on a short segment", () => {
    const d = pathOf([[0, 0], [0, 50], [6, 50], [6, 100]]);
    expect(d).toContain("L0,47"); // half the 6px run
  });
  it("draws a straight line without corners", () => {
    expect(pathOf([[0, 0], [0, 80]])).toBe("M0,0 L0,80");
  });
});

describe("simplify and longestSegment", () => {
  it("drops repeats and points in the middle of a run", () => {
    expect(simplify([[0, 0], [0, 0], [0, 20], [0, 50], [40, 50]])).toEqual([[0, 0], [0, 50], [40, 50]]);
  });
  it("finds the longest segment", () => {
    expect(longestSegment([[0, 0], [0, 10], [200, 10], [200, 40]])).toEqual([[0, 10], [200, 10]]);
  });
});
