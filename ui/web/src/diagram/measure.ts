// Text widths for the topology map, measured rather than guessed
// (docs/plans/completed/NETWORK-MAP-LOOK.md 2.2). A canvas 2D context's measureText
// gives the width of a string in a CSS font; widths are cached per font and
// text. The map's fonts (Fira Sans, Fira Code, public/fonts) must be loaded
// before measuring, or the widths are the fallback font's: loadMapFonts()
// waits for them, with a timeout, and calls back once more if they arrive
// after it, so the map can measure again.

/** The fonts the map draws text in. Keep in step with the .g-* rules in styles.css. */
export const FONTS = {
  title: '600 12px "Fira Sans", system-ui, sans-serif', // .g-title
  line: '400 12px "Fira Sans", system-ui, sans-serif', // .g-line
  group: '600 13px "Fira Sans", system-ui, sans-serif', // .g-group-title
  label: '400 11px "Fira Sans", system-ui, sans-serif', // .g-edge-label text
  mono: '400 12px "Fira Code", ui-monospace, monospace', // .g-mono: IPs and FQDNs
  vm: '400 11px "Fira Code", ui-monospace, monospace', // .g-vm: the VM ID in a card's header
  mark: '600 9.5px "Fira Sans", system-ui, sans-serif', // .g-mark text: the pills on a card's corner
  section: '600 9.5px "Fira Sans", system-ui, sans-serif', // .g-section: SERVICES, HARDWARE
  tile: '600 11px "Fira Sans", system-ui, sans-serif', // .g-tile-name
  tileSub: '400 10px "Fira Sans", system-ui, sans-serif', // .g-tile-sub, .g-hardware
  tag: '400 10px "Fira Code", ui-monospace, monospace', // .g-tile-tag
} as const;

/** The part of CanvasRenderingContext2D measuring needs, so tests can pass a stub. */
export interface TextContext {
  font: string;
  measureText(text: string): { width: number };
}

const ELLIPSIS = "…";

export class Measurer {
  private cache = new Map<string, number>();
  private ctx: TextContext | null;
  private readonly make: () => TextContext | null;

  constructor(make: () => TextContext | null) {
    this.make = make;
    this.ctx = null;
  }

  /** The width of text in font, in CSS pixels. Without a context (no canvas), about 0.55em a character. */
  width(text: string, font: string): number {
    const key = `${font}\u0000${text}`;
    const hit = this.cache.get(key);
    if (hit !== undefined) return hit;
    this.ctx ??= this.make();
    let w: number;
    if (this.ctx) {
      this.ctx.font = font;
      w = this.ctx.measureText(text).width;
    } else {
      w = text.length * fontSize(font) * 0.55;
    }
    this.cache.set(key, w);
    return w;
  }

  /** text, or the longest start of it that fits in max pixels with "…" after it (at least one character). */
  cut(text: string, max: number, font: string): string {
    if (this.width(text, font) <= max) return text;
    const chars = [...text]; // whole code points, so a cut never splits one
    let lo = 1;
    let hi = chars.length - 1;
    // The longest prefix p with width(p + "…") <= max, found by bisection; widths only grow with length.
    while (lo < hi) {
      const mid = Math.ceil((lo + hi) / 2);
      if (this.width(chars.slice(0, mid).join("") + ELLIPSIS, font) <= max) lo = mid;
      else hi = mid - 1;
    }
    return chars.slice(0, Math.max(1, lo)).join("") + ELLIPSIS;
  }

  /** Forget every width, after the fonts change. */
  clear() {
    this.cache.clear();
  }
}

const fontSize = (font: string) => Number(font.match(/(\d+(?:\.\d+)?)px/)?.[1] ?? 12);

function canvasContext(): TextContext | null {
  if (typeof document === "undefined") return null;
  return document.createElement("canvas").getContext("2d");
}

/** The map's measurer, on a canvas of its own. */
export const measure = new Measurer(canvasContext);

/** How long the first layout waits for the fonts before measuring with the fallback. */
export const FONT_TIMEOUT_MS = 1500;

/**
 * Loads every font in FONTS, then calls ready(). If they haven't loaded within
 * FONT_TIMEOUT_MS, ready() is called anyway and again, after the cache is
 * cleared, once they do. Returns a function that stops the late call.
 */
export function loadMapFonts(ready: () => void, fonts: FontFaceSet | undefined = globalThis.document?.fonts): () => void {
  let stopped = false;
  if (!fonts) {
    ready();
    return () => {};
  }
  const timer = setTimeout(() => { if (!stopped) ready(); }, FONT_TIMEOUT_MS);
  Promise.all(Object.values(FONTS).map((f) => fonts.load(f)))
    .catch(() => undefined)
    .then(() => {
      if (stopped) return;
      clearTimeout(timer);
      measure.clear();
      ready(); // the first call, or the late one after the timeout
    });
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}
