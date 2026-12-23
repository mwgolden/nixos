// Where edge labels go (docs/plans/completed/NETWORK-MAP-LOOK.md 2.3): on a run of
// their trace, longest first, nudged along it until they touch nothing
// placed before them. Pure functions, no DOM.

import type { DiagramEdge, DiagramModel } from "../api";
import { LINE_H, type Level } from "./card";
import type { Box } from "./layout";
import type { Point } from "./route";
import type { Trace } from "./traces";

export interface LabelItem {
  key: string;
  w: number;
  h: number;
  /** The runs it may sit on, best first. */
  segments: [Point, Point][];
}

/** Where along a run to try, in order: the middle, then out towards the ends. */
const STOPS = [0.5, 0.38, 0.62, 0.26, 0.74, 0.14, 0.86];
/** Space kept around a label. */
const MARGIN = 3;

const hits = (a: Box, b: Box) =>
  a.x < b.x + b.w + MARGIN && b.x < a.x + a.w + MARGIN && a.y < b.y + b.h + MARGIN && b.y < a.y + a.h + MARGIN;

/**
 * Places each item, in order, at the first stop on its runs where it clears
 * the obstacles and every label placed before it. An item with nowhere clear
 * goes where it overlaps least, so it is still shown. Returns each label's
 * centre.
 */
export function placeLabels(items: LabelItem[], obstacles: Box[]): Map<string, Point> {
  const placed: Box[] = [];
  const out = new Map<string, Point>();
  for (const it of items) {
    let best: { at: Point; box: Box; cost: number } | null = null;
    for (const [a, b] of it.segments) {
      for (const t of STOPS) {
        const at: Point = [Math.round(a[0] + (b[0] - a[0]) * t), Math.round(a[1] + (b[1] - a[1]) * t)];
        const box = { x: at[0] - it.w / 2, y: at[1] - it.h / 2, w: it.w, h: it.h };
        const cost = placed.filter((p) => hits(box, p)).length * 10 + obstacles.filter((o) => hits(box, o)).length;
        if (!best || cost < best.cost) best = { at, box, cost };
        if (cost === 0) break;
      }
      if (best?.cost === 0) break;
    }
    if (!best) continue;
    placed.push(best.box);
    out.set(it.key, best.at);
  }
  return out;
}

/** A route's runs, longest first. */
export function runs(points: Point[]): [Point, Point][] {
  const segs = points.slice(1).map((p, i) => [points[i], p] as [Point, Point]);
  const len = ([a, b]: [Point, Point]) => Math.abs(b[0] - a[0]) + Math.abs(b[1] - a[1]);
  return segs.filter((s) => len(s) > 0).sort((p, q) => len(q) - len(p));
}

/** An edge's label: the edges it speaks for (several when merged), its kind, and the runs of its traces. */
export interface EdgeLabel { edges: number[]; kind: DiagramEdge["kind"]; segments: [Point, Point][] }

/**
 * The labels to show and where. Links' labels come first and are always
 * shown, except at level 1; another edge's is shown while hot(edges). A
 * drop belongs to its host and carries none. Labels keep clear of the
 * cards, the group titles and each other.
 */
export function layoutLabels(model: DiagramModel, traces: Trace[], boxes: Map<string, Box>, opts: {
  level: Level;
  hot: (edges: number[]) => boolean;
  width: (l: EdgeLabel) => number;
  titleWidth: (text: string) => number;
}): { shown: [string, EdgeLabel][]; at: Map<string, Point> } {
  const byKey = new Map<string, EdgeLabel>();
  for (const t of traces) {
    if (t.edge < 0 || t.node || !model.edges[t.edge]?.lines.length) continue;
    const key = t.edges.join(",");
    const l = byKey.get(key) ?? { edges: t.edges, kind: t.kind, segments: [] };
    l.segments.push(...runs(t.route.points));
    byKey.set(key, l);
  }
  const shown = opts.level === 1 ? [] : [...byKey].filter(([, l]) => l.kind === "link" || opts.hot(l.edges))
    .sort(([, p], [, q]) => (p.kind === "link" ? 0 : 1) - (q.kind === "link" ? 0 : 1));
  const len = ([a, b]: [Point, Point]) => Math.abs(b[0] - a[0]) + Math.abs(b[1] - a[1]);
  const titles = model.groups.flatMap((g) => {
    const b = boxes.get(g.id);
    return b ? [{ x: b.x + 8, y: b.y + 8, w: Math.min(b.w - 16, opts.titleWidth(g.lines[0] ?? "") + 12), h: 18 + LINE_H * Math.max(0, g.lines.length - 1) }] : [];
  });
  const cards = model.nodes.map((n) => boxes.get(n.id)).filter((b): b is Box => !!b);
  const at = placeLabels(shown.map(([key, l]) => ({
    key, w: opts.width(l), h: 20, segments: [...l.segments].sort((p, q) => len(q) - len(p)),
  })), [...cards, ...titles]);
  return { shown, at };
}
