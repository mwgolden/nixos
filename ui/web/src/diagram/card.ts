// What a node's card shows (docs/plans/completed/NETWORK-MAP-LOOK.md 2.2): a header of
// name · type with the VM ID on the right, mono lines (addresses), then the
// other lines, in its zone's colour. Pure functions, no DOM.
//
// The model gives each node pre-formatted lines, written for the Markdown
// and Mermaid diagrams too ("gitea, VM 114", "gitea, 10.1.0.14", "tcp 3000"),
// and, from M5, the fields they're written from (vm_id, ip, fqdn, services,
// hardware). cardOf reads the lines, leaving any it doesn't recognise as they
// are, then takes the fields where the model has them. At level 3 a card adds
// its FQDN and its SERVICES and HARDWARE sections.

import type { DiagramHardware, DiagramNode, DiagramService } from "../api";

/** Height of one line of text in a card or group. */
export const LINE_H = 17;
/** The first baseline in a card, from its top. */
export const HEAD_Y = 23;
/** The extra height of the upstream cloud, for its bumps above the text. */
export const CLOUD_TOP = 30;

export type Zone = "upstream" | "lan" | "dmz" | "vpn" | "transit" | "other";
export type CardShape = "card" | "cloud" | "pill" | "plain";

export interface Card {
  shape: CardShape;
  name: string;
  type?: string;
  vm?: string; // "VM 114"
  mono: string[]; // addresses, drawn in Fira Code
  lines: string[]; // the rest
  fqdn?: string; // level 3, under the addresses
  services?: ServiceTile[]; // level 3: the SERVICES section
  hardware?: string; // level 3: the HARDWARE line
}

/** A service tile: what reaches the host, a line about it, and its protocol and port. */
export interface ServiceTile { kind: DiagramService["kind"]; name: string; sub: string; tag: string; proto: string; port: number | string }

/** The sections at level 3: a label, then a tile a row; and the hardware line. */
export const SECTION_H = 16;
export const TILE_H = 30;
export const TILE_GAP = 4;
export const HARDWARE_H = 20;
const SECTIONS_TOP = 6;

/** The zone a node's colour comes from. A home network is the upstream zone, for the networks on it. */
export function zoneOf(n: DiagramNode): Zone {
  if (n.kind === "upstream" || n.kind === "upstream_host" || n.kind === "gateway") return "upstream";
  if (n.kind === "vpn") return "vpn";
  // A transit gateway, what's across it, and on a transit network the gateway and its attachments.
  if (n.kind === "transit" || n.kind === "transit_host" || n.kind === "attachment" || n.group === "transit") return "transit";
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
const IFACE = /^(WAN|LAN|DMZ|TRANSIT) /;

/** A limited forward's sources, short: ", from home.ws and 1 more"; "" for anyone. */
export function sourcesText(from: string[]): string {
  if (from.length === 0) return "";
  return `, from ${from[0]}${from.length > 1 ? ` and ${from.length - 1} more` : ""}`;
}

/** A service as its tile shows it. */
export function tileOf(s: DiagramService): ServiceTile {
  const base = { kind: s.kind, name: s.name, tag: `${s.proto} ${s.port}`, proto: s.proto, port: s.port };
  if (s.kind === "route") return { ...base, sub: `${s.fqdn}${s.external ? "" : " (internal)"}` };
  if (s.kind === "forward") return { ...base, sub: `forwarded from WAN :${s.wan_port}${sourcesText(s.from ?? [])}` };
  return { ...base, sub: `DMZ access from ${s.from}` };
}

/** A VM's size in a few words; what the file leaves unset is the template's. */
export function hardwareText(hw: DiagramHardware): string {
  const memory = hw.memory_mb ? (hw.memory_mb % 1024 === 0 ? `${hw.memory_mb / 1024} GB` : `${hw.memory_mb} MB`) : null;
  const size = hw.cores || memory
    ? [hw.cores && `${hw.cores} core${hw.cores === 1 ? "" : "s"}`, memory].filter(Boolean).join(" · ")
    : "template size";
  return [size, hw.cpu && `cpu ${hw.cpu}`, disksText(hw), swapText(hw)].filter(Boolean).join(" · ");
}

/** The swap in a few words: "swap 2 GB", or "zram 1 GB" (docs/plans/completed/SWAP.md). */
function swapText(hw: DiagramHardware): string | null {
  if (!hw.swap) return null;
  const mb = hw.swap.size_mb;
  return `${hw.swap.kind === "zram" ? "zram" : "swap"} ${mb % 1024 === 0 ? `${mb / 1024} GB` : `${mb} MB`}`;
}

/** The data disks in a few words: one disk where its type puts it is just its size. Disks marked for removal are left out. */
function disksText(hw: DiagramHardware): string | null {
  const disks = (hw.data_disks ?? []).filter((d) => !d.remove);
  if (disks.length === 0) return null;
  if (disks.length === 1) return `data ${disks[0].size_gb} GB${disks[0].default ? "" : ` at ${disks[0].mount}`}`;
  return `data ${disks.map((d) => d.size_gb).join(" + ")} GB`;
}

export function cardOf(n: DiagramNode): Card {
  const card = linesCard(n);
  // The model's fields, where it has them, over what was read from the lines.
  if (n.vm_id === undefined) return card;
  card.vm = `VM ${n.vm_id}`;
  if ((n.kind === "host" || n.kind === "upstream_host" || n.kind === "transit_host") && n.ip) card.mono = [n.ip];
  if (n.fqdn && n.kind !== "router_ref") card.fqdn = n.fqdn;
  if (n.services?.length) card.services = n.services.map(tileOf);
  if (n.hardware && n.kind !== "router_ref") card.hardware = hardwareText(n.hardware);
  return card;
}

/** The card as the node's lines describe it. */
function linesCard(n: DiagramNode): Card {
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
    case "transit_host":
    case "upstream_host": {
      const [typed, ...more] = rest;
      return {
        shape: "card", name: first, type: n.type,
        mono: typed !== undefined ? [afterType(typed)] : [], lines: present(more),
      };
    }
    case "gateway":
      return { shape: "card", name: first, mono: rest.slice(0, 1), lines: present(rest.slice(1)) };
    case "transit":
      // "transit gateway transit", "vlan 101, link 10.255.0.0/30", "route table spokes".
      return { shape: "card", name: n.network ?? first, type: "transit gateway",
               mono: n.link ? [n.link] : [], lines: present(rest.filter((l) => !l.startsWith("vlan ")).concat(
                 n.vlan !== undefined ? [`vlan ${n.vlan}`] : [])) };
    case "attachment":
      // "lab 10.1.0.0/24, 10.1.1.0/24", "vlan 101, router 10.255.0.2", "route table spokes".
      return { shape: "card", name: n.network ?? first, type: "attached",
               mono: n.subnets ?? [], lines: present(rest) };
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

/**
 * How much a card shows (docs/plans/completed/NETWORK-MAP-LOOK.md 2.2): 1, the header
 * only; 2, with its addresses and its ports; 3, everything (and, from M5,
 * the SERVICES and HARDWARE tiles).
 */
export type Level = 1 | 2 | 3;
export const LEVELS: Level[] = [1, 2, 3];
/** The zoom (d3-zoom's k) where level 2 and level 3 start. */
export const LEVEL_AT: [number, number] = [0.6, 1.2];
/** How far past a threshold the zoom must go before the level changes back, so it doesn't flicker. */
export const LEVEL_SLACK = 0.05;

/** The level for zoom k, given the level shown now. */
export function levelFor(k: number, now: Level): Level {
  const [two, three] = LEVEL_AT;
  // A threshold is crossed upwards at t + slack and downwards at t - slack.
  const up = (t: number) => k >= t + LEVEL_SLACK;
  const down = (t: number) => k < t - LEVEL_SLACK;
  let level = now;
  if (level === 1 && up(two)) level = 2;
  if (level === 2 && up(three)) level = 3;
  if (level === 3 && down(three)) level = 2;
  if (level === 2 && down(two)) level = 1;
  // A jump across both thresholds at once (Fit, the buttons) lands where k says.
  if (k >= three + LEVEL_SLACK) return 3;
  if (k < two - LEVEL_SLACK) return 1;
  return level;
}

/** A line of ports, which level 2 shows: "tcp 443, tcp 80". */
const PORTS = /^(tcp|udp) \d+(, (tcp|udp) \d+)*$/;

/** The rows a card shows below its header at a level. */
export function rowsAt(c: Card, level: Level): { mono: string[]; lines: string[] } {
  if (level === 1) return { mono: [], lines: [] };
  if (level === 2) return { mono: c.mono, lines: c.lines.filter((l) => PORTS.test(l)) };
  return { mono: c.fqdn ? [...c.mono, c.fqdn] : c.mono, lines: c.lines };
}

/** The height of a card's SERVICES and HARDWARE sections at a level (only level 3 has them). */
export function sectionsHeight(c: Card, level: Level): number {
  if (level !== 3 || c.shape !== "card") return 0;
  const services = c.services?.length ? SECTION_H + c.services.length * (TILE_H + TILE_GAP) : 0;
  const hardware = c.hardware ? HARDWARE_H : 0;
  return services || hardware ? SECTIONS_TOP + services + hardware : 0;
}

export const cardRows = (c: Card, level: Level = 3) => {
  const r = rowsAt(c, level);
  return 1 + r.mono.length + r.lines.length;
};

/** The height of a node's card at a level. */
export function cardHeight(c: Card, level: Level = 3): number {
  return 22 + cardRows(c, level) * LINE_H + (c.shape === "cloud" ? CLOUD_TOP : 0) + sectionsHeight(c, level);
}

/** Where a card's sections start, from its top. */
export const sectionsTop = (c: Card, level: Level) => 22 + cardRows(c, level) * LINE_H - 8 + SECTIONS_TOP;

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
