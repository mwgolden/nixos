// labels.ts: labels on their runs, clear of each other and of the cards.

import { describe, expect, it } from "vitest";
import type { Box } from "./layout";
import { placeLabels, runs } from "./labels";

const overlap = (a: Box, b: Box) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
const boxAt = ([x, y]: [number, number], w: number, h: number): Box => ({ x: x - w / 2, y: y - h / 2, w, h });

describe("placeLabels", () => {
  it("puts a lone label in the middle of its longest run", () => {
    const at = placeLabels([{ key: "a", w: 60, h: 20, segments: runs([[0, 0], [0, 40], [200, 40], [200, 60]]) }], []);
    expect(at.get("a")).toEqual([100, 40]);
  });

  it("moves a label along its run to clear one placed before it", () => {
    const seg: [[number, number], [number, number]] = [[0, 0], [300, 0]];
    const at = placeLabels([{ key: "a", w: 80, h: 20, segments: [seg] }, { key: "b", w: 80, h: 20, segments: [seg] }], []);
    expect(at.get("a")).toEqual([150, 0]);
    expect(overlap(boxAt(at.get("a")!, 80, 20), boxAt(at.get("b")!, 80, 20))).toBe(false);
  });

  it("keeps off the cards when it can", () => {
    const card = { x: 120, y: -30, w: 60, h: 60 };
    const at = placeLabels([{ key: "a", w: 40, h: 20, segments: [[[0, 0], [300, 0]]] }], [card]);
    expect(overlap(boxAt(at.get("a")!, 40, 20), card)).toBe(false);
  });

  it("tries the next run when the first is full", () => {
    const at = placeLabels([
      { key: "a", w: 100, h: 20, segments: [[[0, 0], [100, 0]]] },
      { key: "b", w: 100, h: 20, segments: [[[0, 0], [100, 0]], [[0, 0], [0, 200]]] },
    ], []);
    expect(at.get("b")![0]).toBe(0);
    expect(overlap(boxAt(at.get("a")!, 100, 20), boxAt(at.get("b")!, 100, 20))).toBe(false);
  });

  it("still shows a label with nowhere clear", () => {
    const seg: [[number, number], [number, number]] = [[0, 0], [10, 0]];
    const at = placeLabels([{ key: "a", w: 80, h: 20, segments: [seg] }, { key: "b", w: 80, h: 20, segments: [seg] }], []);
    expect(at.has("b")).toBe(true);
  });
});
