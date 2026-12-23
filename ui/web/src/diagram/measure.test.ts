// measure.ts with a stub canvas context: every character is 6px wide in a
// 400 font and 8px in a 600 one, so the expected cuts can be worked out.

import { afterEach, describe, expect, it, vi } from "vitest";
import { FONT_TIMEOUT_MS, FONTS, loadMapFonts, Measurer, type TextContext } from "./measure";

function stub() {
  const calls: string[] = [];
  const ctx: TextContext = {
    font: "",
    measureText(text: string) {
      calls.push(`${this.font}|${text}`);
      return { width: [...text].length * (this.font.startsWith("600") ? 8 : 6) };
    },
  };
  return { ctx, calls, measurer: new Measurer(() => ctx) };
}

describe("Measurer.width", () => {
  it("measures in the font asked for", () => {
    const { measurer } = stub();
    expect(measurer.width("gitea", FONTS.line)).toBe(30);
    expect(measurer.width("gitea", FONTS.title)).toBe(40);
  });

  it("caches per font and text", () => {
    const { measurer, calls } = stub();
    measurer.width("gitea", FONTS.line);
    measurer.width("gitea", FONTS.line);
    measurer.width("gitea", FONTS.title);
    expect(calls).toHaveLength(2);
    measurer.clear();
    measurer.width("gitea", FONTS.line);
    expect(calls).toHaveLength(3);
  });

  it("guesses from the font size without a canvas", () => {
    const m = new Measurer(() => null);
    expect(m.width("abcd", FONTS.line)).toBeCloseTo(4 * 12 * 0.55);
  });
});

describe("Measurer.cut", () => {
  it("leaves text that fits", () => {
    const { measurer } = stub();
    expect(measurer.cut("gitea, VM 102", 78, FONTS.line)).toBe("gitea, VM 102");
  });

  it("cuts to the longest start that fits with the ellipsis", () => {
    const { measurer } = stub();
    // 60px at 6px a character: nine characters and "…".
    const out = measurer.cut("router of workstation-lab, VM 301", 60, FONTS.line);
    expect(out).toBe("router of…");
    expect(measurer.width(out, FONTS.line)).toBeLessThanOrEqual(60);
    // One more character would not fit.
    expect(measurer.width("router of " + "…", FONTS.line)).toBeGreaterThan(60);
  });

  it("cuts at the right width in each font", () => {
    const { measurer } = stub();
    const name = "webserver-lab, VM 111";
    expect(measurer.cut(name, 80, FONTS.line)).toBe("webserver-la…"); // 13 × 6 = 78
    expect(measurer.cut(name, 80, FONTS.title)).toBe("webserver…"); // 10 × 8 = 80
  });

  it("keeps at least one character", () => {
    const { measurer } = stub();
    expect(measurer.cut("openbao", 3, FONTS.line)).toBe("o…");
  });

  it("never splits a code point", () => {
    const { measurer } = stub();
    expect(measurer.cut("😀😀😀😀", 18, FONTS.line)).toBe("😀😀…");
  });

  it("leaves empty text alone", () => {
    const { measurer } = stub();
    expect(measurer.cut("", 0, FONTS.line)).toBe("");
  });
});

describe("loadMapFonts", () => {
  afterEach(() => vi.useRealTimers());

  const fontSet = (load: () => Promise<unknown>) => ({ load }) as unknown as FontFaceSet;

  it("calls back once the fonts load", async () => {
    const ready = vi.fn();
    loadMapFonts(ready, fontSet(() => Promise.resolve([])));
    await vi.waitFor(() => expect(ready).toHaveBeenCalledTimes(1));
  });

  it("calls back at the timeout, then again when the fonts arrive late", async () => {
    vi.useFakeTimers();
    let arrive!: () => void;
    const late = new Promise<void>((r) => { arrive = r; });
    const ready = vi.fn();
    loadMapFonts(ready, fontSet(() => late));
    expect(ready).not.toHaveBeenCalled();
    vi.advanceTimersByTime(FONT_TIMEOUT_MS);
    expect(ready).toHaveBeenCalledTimes(1);
    arrive();
    await vi.waitFor(() => expect(ready).toHaveBeenCalledTimes(2));
  });

  it("still calls back when a font fails to load", async () => {
    const ready = vi.fn();
    loadMapFonts(ready, fontSet(() => Promise.reject(new Error("no font"))));
    await vi.waitFor(() => expect(ready).toHaveBeenCalledTimes(1));
  });

  it("stops calling back once stopped", async () => {
    vi.useFakeTimers();
    let arrive!: () => void;
    const ready = vi.fn();
    const stop = loadMapFonts(ready, fontSet(() => new Promise<void>((r) => { arrive = r; })));
    stop();
    vi.advanceTimersByTime(FONT_TIMEOUT_MS);
    arrive();
    await Promise.resolve();
    await Promise.resolve();
    expect(ready).not.toHaveBeenCalled();
  });

  it("calls back at once without a font set", () => {
    const ready = vi.fn();
    loadMapFonts(ready, undefined);
    expect(ready).toHaveBeenCalledTimes(1);
  });
});
