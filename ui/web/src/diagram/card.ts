// What a node's card shows (docs/plans/NETWORK-MAP-LOOK.md 2.2): a header of
// name · type with the VM ID on the right, mono lines (addresses), then the
// other lines, in its zone's colour. Pure functions, no DOM.
//
// The model gives each node pre-formatted lines, written for the Markdown
// and Mermaid diagrams too ("gitea, VM 114", "gitea, 10.1.0.14", "tcp 3000").
// Until the model has structured fields (M5), cardOf reads those lines, and
// leaves any line it doesn't recognise as it is.

import type { DiagramNode } from "../api";

/** Height of one line of text in a card or group. */
export const LINE_H = 17;
/** The first baseline in a card, from its top. */
export const HEAD_Y = 23;
/** The extra height of the upstream cloud, for its bumps above the text. */
export const CLOUD_TOP = 30;

export type Zone = "upstream" | "lan" | "dmz" | "vpn" | "other";
export type CardShape = "card" | "cloud" | "pill" | "plain";

export interface Card {
  shape: CardShape;
  name: string;
  type?: string;
  vm?: string; // "VM 114"
  mono: string[]; // addresses, drawn in Fira Code
  lines: string[]; // the rest
}

/** The zone a node's colour comes from. A home network is the upstream zone, for the networks on it. */
export function zoneOf(n: DiagramNode): Zone {
  if (n.kind === "upstream" || n.kind === "upstream_host" || n.kind === "gateway") return "upstream";
  if (n.kind === "vpn") return "vpn";
  if (n.group === "lan" || n.group === "dmz") return n.group;
  if (n.group === "net") return "upstream";
  return "other";
}

/** "gitea, VM 114" → ["gitea", "VM 114"]. */
function splitVm(line: string): [string, string | undefined] {
  const m = line.match(/^(.*), (VM \d+)$/);
  return m ? [m[1], m[2]] : [line, undefined];
}

/** "gitea, 10.1.0.14" → "10.1.0.14": the address after the type. */
const afterType = (line: string) => line.slice(line.lastIndexOf(", ") + 2);

const present = (lines: string[]) => lines.filter((l) => l.trim() !== "");
const IFACE = /^(WAN|LAN|DMZ) /;

export function cardOf(n: DiagramNode): Card {
  const [first = "", ...rest] = n.lines;
  switch (n.kind) {
    case "host": {
      const [name, vm] = splitVm(first);
      const [typed, ...more] = rest;
      return {
        shape: "card", name: n.name ?? name, type: n.type, vm,
        mono: typed !== undefined ? [afterType(typed)] : [], lines: present(more),
      };
    }
    case "router":
    case "router_ref": {
      const [name, vm] = splitVm(first);
      return {
        shape: "card", name: n.name ?? name, type: n.kind === "router" ? "router" : undefined, vm,
        mono: rest.filter((l) => IFACE.test(l)), lines: present(rest.filter((l) => !IFACE.test(l))),
      };
    }
    case "upstream_host": {
      const [typed, ...more] = rest;
      return {
        shape: "card", name: first, type: n.type,
        mono: typed !== undefined ? [afterType(typed)] : [], lines: present(more),
      };
    }
    case "gateway":
      return { shape: "card", name: first, mono: rest.slice(0, 1), lines: present(rest.slice(1)) };
    case "upstream": {
      // "home 192.168.1.0/24 on vmbr0": the network's name, then its CIDR and bridge.
      const m = first.match(/^(\S+) (.+)$/);
      return { shape: "cloud", name: m ? m[1] : first, mono: m ? [m[2]] : [], lines: present(rest) };
    }
    case "vpn":
      return { shape: "pill", name: first, mono: rest.slice(0, 1), lines: present(rest.slice(1)) };
    case "ca":
      return { shape: "pill", name: first, mono: [], lines: present(rest) };
    default:
      return { shape: "plain", name: first, mono: [], lines: present(rest) };
  }
}

export const cardRows = (c: Card) => 1 + c.mono.length + c.lines.length;

/** The height of a node's card. */
export function cardHeight(c: Card): number {
  return 22 + cardRows(c) * LINE_H + (c.shape === "cloud" ? CLOUD_TOP : 0);
}

/** Text width in a font, and cutting text to a width: measure.ts's Measurer, or a stub in tests. */
export interface Fit {
  width(text: string, font: string): number;
  cut(text: string, max: number, font: string): string;
}

export const TYPE_SEP = " · ";

/**
 * The header's name and type, fitted to max pixels. The name comes first:
 * the type is cut, then dropped, before the name is. A type the same as the
 * name isn't shown.
 */
export function fitHeader(fit: Fit, name: string, type: string | undefined, max: number, nameFont: string, typeFont: string) {
  if (type === name) type = undefined; // "gitea · gitea" says nothing more than "gitea"
  const nameW = fit.width(name, nameFont);
  if (!type) return { name: fit.cut(name, max, nameFont), type: undefined };
  const sepW = fit.width(TYPE_SEP, typeFont);
  if (nameW + sepW + fit.width(type, typeFont) <= max) return { name, type };
  // Room for the separator and at least two characters of the type, with the ellipsis.
  const room = max - nameW - sepW;
  if (room >= fit.width(type.slice(0, 2) + "…", typeFont)) return { name, type: fit.cut(type, room, typeFont) };
  return { name: fit.cut(name, max, nameFont), type: undefined };
}

/** A cloud filling w × h: lobes along the top and sides, a flat bottom. */
export function cloudPath(w: number, h: number): string {
  const pts: [number, number][] = [
    [0.1 * w, h], [0.06 * w, 0.52 * h], [0.27 * w, 0.28 * h], [0.55 * w, 0.2 * h], [0.84 * w, 0.36 * h], [0.92 * w, h],
  ];
  const f = (v: number) => Math.round(v * 10) / 10;
  let d = `M${f(pts[0][0])},${f(pts[0][1])}`;
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1];
    const [x1, y1] = pts[i];
    const r = f(Math.hypot(x1 - x0, y1 - y0) * 0.62); // a lobe about a quarter of its chord high
    // Clockwise on screen, so each lobe bulges outward.
    d += ` A${r},${r} 0 0 1 ${f(x1)},${f(y1)}`;
  }
  return `${d} Z`;
}

/** The zone band: the card's left edge and its rounded corners, as one stroke. */
export function bandPath(h: number, r = 8): string {
  const i = 1; // inset, so the 3px stroke sits on the border
  return `M${r},${i} A${r - i},${r - i} 0 0 0 ${i},${r} V${h - r} A${r - i},${r - i} 0 0 0 ${r},${h - i}`;
}
