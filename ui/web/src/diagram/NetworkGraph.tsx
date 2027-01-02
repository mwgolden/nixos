// The topology view: network_diagram_model (plugins/filter/network_diagram.py)
// drawn as SVG in its fixed layout (layout.ts), with d3 for zoom and pan.
// React renders every element; d3-zoom only owns the pointer and wheel
// events on the <svg> and reports the transform. Operators can drag hosts
// to new places, kept in the network's <name>.layout.json; / searches;
// the overlay colours hosts by their last deploy; right-click (or Shift+F10)
// opens a host's menu. uses: edges (docs/plans/completed/HOST-DEPENDENCIES.md) can be
// hidden, and a host whose deploy would stop on one carries a badge.
//
// Colours come only from CSS tokens (styles.css, .network-graph), never from
// JS or attributes, so a change of mode (data-theme on <html>) restyles
// the map without a render: the layout, zoom and selection stay as they are.

import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { select } from "d3-selection";
import { zoom as d3zoom, zoomIdentity, type ZoomBehavior, type ZoomTransform } from "d3-zoom";
import type { DiagramEdge, DiagramModel, DiagramNode, HostState } from "../api";
import { applyPins, bounds, edgeLabel, layout, LINE_H, networkFrame, type Box, type Pins } from "./layout";
import { bandPath, cardOf, cloudPath, CLOUD_TOP, fitHeader, HEAD_Y, levelFor, LEVELS, rowsAt, SECTION_H, sectionsTop, TILE_GAP, TILE_H,
  TYPE_SEP, zoneOf, type Card, type Level } from "./card";
import { iconFor, serviceIcon, type Icon } from "./icons";
import { FONTS, loadMapFonts, measure } from "./measure";
import { layoutLabels } from "./labels";
import { networkRows } from "./panels";
import { partId } from "./parts";
import { pathOf } from "./route";
import { networkTraces, type Trace } from "./traces";
import { STATE_LABEL, stateOf } from "./state";
import type { HostActivity } from "../RunConsole";

const SCALE: [number, number] = [0.25, 3];
const FIT_PAD = 24;
const FIT_TOP = 64; // under the title panel
const MINI_W = 180;
const MINI_H = 120;
const GRID = 24;
const DETAIL_KEY = "nixlab.detail";
/** The Detail setting under the canvas: auto follows the zoom; compact and full lock level 1 or 3. */
type Detail = "auto" | "compact" | "full";

/** text cut to fit width pixels in font, with "…" (measure.ts). */
const cut = (text: string, width: number, font: string = FONTS.line) => measure.cut(text, width, font);

/** Another network's router, the upstream network or a host on it, a transit gateway, a host across
 * it, or a network attached to one, opens that network's page. */
const OPENS = new Set<DiagramNode["kind"]>(["router_ref", "upstream", "upstream_host", "transit", "transit_host", "attachment"]);
const opensNetwork = (n: DiagramNode) => !!n.network && OPENS.has(n.kind);
/** A host on another network: its page opens with it selected. */
const elsewhere = (n: DiagramNode) => n.kind === "upstream_host" || n.kind === "transit_host";
/** Hosts this page's panel shows: not the CA, and not a host on another network. */
const selectable = (n: DiagramNode) => !!n.host && n.kind !== "ca" && !elsewhere(n);
/** Nodes a click selects: those hosts, and the VPN, whose panel is its own (parts.ts). */
const selectsSomething = (n: DiagramNode) => selectable(n) || n.kind === "vpn";

/** The drop target under a point on the screen, among candidate node or group ids; null if none. */
export type HitTest = (clientX: number, clientY: number, candidates: Set<string>) => string | null;

export interface MenuItem { label: string; onSelect: () => void; disabled?: boolean; title?: string; danger?: boolean }
export interface LastDeploy { ok: boolean; when: string }

interface Props {
  pins?: Pins; // where hosts were dragged to
  onPinsChange?: (pins: Pins) => void; // given: hosts can be dragged (operators)
  lastDeploy?: Map<string, LastDeploy>; // by host id, for tooltips and the overlay
  menuFor?: (hostId: string) => MenuItem[]; // a host's context menu
  activity?: Map<string, HostActivity>; // hosts a run is touching (RunConsole), by host id
  // Hosts the draft adds or changes, and those whose saved application settings aren't deployed yet, by host id.
  marks?: Map<string, Mark>;
  markTitles?: Map<string, string>; // each mark's tooltip, by host ID: what changed, or the problems
  drop?: { targets: Map<string, { ok: boolean }>; over: string | null } | null; // while a palette item is dragged
  hitRef?: React.MutableRefObject<HitTest | null>;
  model: DiagramModel;
  hosts: HostState[];
  known: boolean;
  selected: string | null;
  onSelect: (hostId: string | null) => void;
}

/** A host's mark: the draft adds or changes it, or its saved application settings aren't deployed yet. */
export type Mark = "added" | "changed" | "pending" | "problem";
const MARK_TEXT: Record<Mark, string> = { added: "UNSAVED", changed: "EDITED", pending: "NOT APPLIED", problem: "PROBLEM" };
const BLOCKED_TEXT = "WON'T DEPLOY";
/** A mark pill's width: its text in FONTS.mark, the CSS letter-spacing (0.04em of 9.5px) and 8px each side. */
const pillW = (text: string) => Math.ceil(measure.width(text, FONTS.mark) + [...text].length * 0.38 + 16);

export function NetworkGraph({ model, hosts, known, selected, onSelect, activity, marks, markTitles, drop, hitRef,
                              pins = {}, onPinsChange, lastDeploy, menuFor }: Props) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const boxRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const zoomRef = useRef<ZoomBehavior<SVGSVGElement, unknown> | null>(null);
  const sideRef = useRef<HTMLDivElement>(null);
  const fittedFor = useRef<string | null>(null);
  // Set once the user zooms or pans; until then the view refits when the box changes size.
  const moved = useRef(false);
  const [transform, setTransform] = useState<ZoomTransform>(zoomIdentity);
  const transformRef = useRef<ZoomTransform>(zoomIdentity);
  transformRef.current = transform;
  // Detail by zoom (card.ts): the level the zoom asks for, unless a level is locked.
  const [autoLevel, setAutoLevel] = useState<Level>(2);
  const [detail, setDetail] = useState<Detail>(() => {
    const v = localStorage.getItem(DETAIL_KEY);
    return v === "compact" || v === "full" ? v : "auto";
  });
  const level: Level = detail === "compact" ? 1 : detail === "full" ? 3 : autoLevel;
  // Where the user last zoomed, on the screen: the level change keeps the card there in place.
  const focusRef = useRef<[number, number] | null>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  // Counts font loads: the text is measured once the map's fonts are in (or
  // their wait times out), and measured again if they arrive late.
  const [fonts, setFonts] = useState(0);
  useEffect(() => loadMapFonts(() => setFonts((n) => n + 1)), []);
  const [hoverNode, setHoverNode] = useState<string | null>(null);
  const [hoverEdge, setHoverEdge] = useState<number | null>(null);
  const [dragPin, setDragPin] = useState<{ id: string; x: number; y: number } | null>(null);
  const [query, setQuery] = useState("");
  const [overlay, setOverlay] = useState(false);
  const [showUses, setShowUses] = useState(() => localStorage.getItem("nixlab.showUses") !== "hidden");
  const hasUses = model.edges.some((e) => e.kind === "uses");
  const [menu, setMenu] = useState<{ hostId: string; x: number; y: number } | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const justDragged = useRef(false);
  const movable = useRef(false);
  movable.current = !!onPinsChange;
  const hasMenu = !!menuFor;

  const placed = useMemo(() => (dragPin ? { ...pins, [dragPin.id]: { x: dragPin.x, y: dragPin.y } } : pins), [pins, dragPin]);
  // One layout for each level; pins keep their x and y at every level.
  const boxesAt = useMemo(() => new Map(LEVELS.map((l) => [l, applyPins(layout(model, l), model, placed)])), [model, placed]);
  const boxes = boxesAt.get(level)!;
  // An isolated network's frame around its own parts, which opens its panel (parts.ts).
  const frame = useMemo(() => networkFrame(model, boxes), [model, boxes]);
  const all = useMemo(() => bounds([...boxes.values(), ...(frame ? [frame] : [])]), [boxes, frame]);
  // The network's links as traces between ports (traces.ts); a dragged node's fall back to elbows.
  const net = useMemo(() => networkTraces(model, boxes, { pinned: new Set(Object.keys(placed)), level, uses: showUses }),
                      [model, boxes, placed, level, showUses]);
  const byHost = useMemo(() => new Map(hosts.map((h) => [h.id, h])), [hosts]);

  // Drop targets are found in the layout's boxes under the zoom, not in the DOM.
  useEffect(() => {
    if (!hitRef) return;
    hitRef.current = (x, y, candidates) => {
      const r = svgRef.current?.getBoundingClientRect();
      if (!r || x < r.left || x > r.right || y < r.top || y > r.bottom) return null;
      const [px, py] = transformRef.current.invert([x - r.left, y - r.top]);
      let best: string | null = null;
      let area = Infinity;
      for (const id of candidates) {
        const b = boxes.get(id);
        if (b && px >= b.x && px <= b.x + b.w && py >= b.y && py <= b.y + b.h && b.w * b.h < area) {
          best = id;
          area = b.w * b.h;
        }
      }
      return best;
    };
    return () => { hitRef.current = null; };
  }, [hitRef, boxes]);
  const dropClass = (id: string) => {
    if (!drop) return "";
    const t = drop.targets.get(id);
    return !t ? " drop-none" : `${t.ok ? " drop-ok" : " drop-no"}${drop.over === id ? " drop-over" : ""}`;
  };

  // The box's size, for fitting and for the minimap's view rectangle.
  useEffect(() => {
    const el = boxRef.current!;
    const ro = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setSize((s) => (s && s.w === width && s.h === height ? s : { w: width, h: height }));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const svg = svgRef.current!;
    const z = d3zoom<SVGSVGElement, unknown>()
      .scaleExtent(SCALE)
      // A press on a host drags the host, for operators; the wheel still zooms anywhere.
      .filter((e: MouseEvent) => (!e.ctrlKey || e.type === "wheel") && !e.button
        && !(e.type !== "wheel" && movable.current && (e.target as Element | null)?.closest?.(".g-node")))
      .on("zoom", (e: { transform: ZoomTransform; sourceEvent: unknown }) => {
        const src = e.sourceEvent as { clientX?: number; clientY?: number } | null;
        if (src) moved.current = true;
        if (src && typeof src.clientX === "number") {
          const r = svg.getBoundingClientRect();
          focusRef.current = [src.clientX - r.left, src.clientY! - r.top];
        } else if (!src) {
          focusRef.current = null; // the buttons, keys and Fit zoom about the centre
        }
        setTransform(e.transform);
        setAutoLevel((now) => levelFor(e.transform.k, now));
      });
    select(svg).call(z).on("dblclick.zoom", null);
    zoomRef.current = z;
    return () => {
      select(svg).on(".zoom", null);
      zoomRef.current = null;
    };
  }, []);

  // The level last drawn, and whether Fit is changing it (Fit places the view itself).
  const shownLevel = useRef(level);
  const skipAnchor = useRef(false);

  // Fit sizes the view from the locked level, or on Auto from level 2, then centres the level that zoom shows.
  const fit = useCallback(() => {
    const z = zoomRef.current;
    const locked: Level | null = detail === "compact" ? 1 : detail === "full" ? 3 : null;
    const mid = bounds(boxesAt.get(locked ?? 2)!.values());
    if (!z || !mid || !size) return;
    // The panels along the top (title, search) get a band of their own, and on a wide box the
    // column on the right (Networks, Legend) keeps its width clear too.
    const h = size.h - FIT_TOP - FIT_PAD;
    const side = size.w > 900 ? (sideRef.current?.offsetWidth ?? 0) : 0;
    const w = size.w - 2 * FIT_PAD - (side ? side + 10 : 0);
    const k = Math.max(SCALE[0], Math.min(1.25, w / mid.w, h / mid.h));
    const shown = locked ?? levelFor(k, 2);
    const b = bounds(boxesAt.get(shown)!.values())!;
    const x = FIT_PAD + (w - b.w * k) / 2 - b.x * k;
    const y = FIT_TOP + (h - b.h * k) / 2 - b.y * k;
    moved.current = false;
    skipAnchor.current = shown !== level;
    select(svgRef.current!).call(z.transform, zoomIdentity.translate(x, y).scale(k));
  }, [boxesAt, size, detail, level]);

  // When the level changes, the cards change height and the rows move. Keep
  // the card nearest where the user zoomed (or the middle of the view) where
  // it was on the screen, so the view doesn't jump.
  useLayoutEffect(() => {
    const from = shownLevel.current;
    shownLevel.current = level;
    const skip = skipAnchor.current;
    skipAnchor.current = false;
    const z = zoomRef.current;
    if (from === level || skip || !z || !size) return;
    const t = transformRef.current;
    const [fx, fy] = t.invert(focusRef.current ?? [size.w / 2, size.h / 2]);
    const before = boxesAt.get(from)!;
    let id: string | null = null;
    let best = Infinity;
    for (const n of model.nodes) {
      const b = before.get(n.id);
      if (!b) continue;
      const d = Math.hypot(b.x + b.w / 2 - fx, b.y + b.h / 2 - fy);
      if (d < best) { best = d; id = n.id; }
    }
    const a = id && before.get(id);
    const b = id && boxes.get(id);
    if (!a || !b) return;
    const dx = b.x + b.w / 2 - (a.x + a.w / 2);
    const dy = b.y + b.h / 2 - (a.y + a.h / 2);
    if (dx || dy) select(svgRef.current!).call(z.translateBy, -dx, -dy);
    // Only the level matters here; the boxes are read as they are when it changes.
  }, [level]);

  // Fit on a new network, and when the box changes size (a panel opening
  // beside it) unless the user has moved the view; not on every reload of
  // host state.
  useEffect(() => {
    if (size && all && (fittedFor.current !== model.network || !moved.current)) {
      fittedFor.current = model.network;
      fit();
    }
  }, [model.network, size, all, fit]);

  // "/" anywhere on the page, outside a field, goes to the search box.
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key !== "/" || (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable))) return;
      e.preventDefault();
      searchRef.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return null;
    return new Set(model.nodes.filter((n) => [...n.lines, n.type ?? "", n.name ?? ""].join(" ").toLowerCase().includes(q)).map((n) => n.id));
  }, [query, model.nodes]);

  // Dragging a host: follows the pointer in diagram units, saved on release.
  const startNodeDrag = (n: DiagramNode, e: React.PointerEvent) => {
    if (!onPinsChange || e.button !== 0) return;
    const b = boxes.get(n.id);
    if (!b) return;
    const x0 = e.clientX, y0 = e.clientY, k = transformRef.current.k;
    let last: { x: number; y: number } | null = null;
    // Moves are drawn once a frame: each one lays out and routes the traces again.
    let frame = 0;
    const move = (ev: PointerEvent) => {
      if (!last && Math.hypot(ev.clientX - x0, ev.clientY - y0) < 4) return;
      last = { x: Math.round(b.x + (ev.clientX - x0) / k), y: Math.round(b.y + (ev.clientY - y0) / k) };
      moved.current = true;
      if (!frame) frame = requestAnimationFrame(() => { frame = 0; if (last) setDragPin({ id: n.id, ...last }); });
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      if (frame) cancelAnimationFrame(frame);
      setDragPin(null);
      if (last) {
        justDragged.current = true;
        setTimeout(() => { justDragged.current = false; }, 0);
        onPinsChange({ ...pins, [n.id]: last });
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const openMenu = (hostId: string, clientX: number, clientY: number) => {
    const r = boxRef.current!.getBoundingClientRect();
    setMenu({ hostId, x: clientX - r.left, y: clientY - r.top });
  };

  const zoomBy = (k: number) => {
    moved.current = true;
    if (zoomRef.current) select(svgRef.current!).call(zoomRef.current.scaleBy, k);
  };
  const panBy = (dx: number, dy: number) => {
    moved.current = true;
    if (zoomRef.current) select(svgRef.current!).call(zoomRef.current.translateBy, dx / transform.k, dy / transform.k);
  };

  // The part of the diagram on screen, in diagram coordinates.
  const view = size && {
    x: -transform.x / transform.k, y: -transform.y / transform.k, w: size.w / transform.k, h: size.h / transform.k,
  };

  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    const step = 60;
    const keys: Record<string, () => void> = {
      ArrowLeft: () => panBy(step, 0),
      ArrowRight: () => panBy(-step, 0),
      ArrowUp: () => panBy(0, step),
      ArrowDown: () => panBy(0, -step),
      "+": () => zoomBy(1.25),
      "=": () => zoomBy(1.25),
      "-": () => zoomBy(0.8),
      "0": fit,
      Escape: () => { setHoverNode(null); setMenu(null); onSelect(null); },
    };
    const act = keys[e.key];
    if (act && !e.altKey && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      act();
    }
  };

  const activate = (n: DiagramNode) => {
    if (justDragged.current) return;
    if (opensNetwork(n)) {
      window.location.hash = elsewhere(n) && n.name
        ? `#/networks/${n.network}/host/${encodeURIComponent(n.name)}` : `#/networks/${n.network}`;
    }
    else onSelect(selectId(n));
  };
  // What a node's selection is called: a host's ID, or the VPN's part.
  const selectId = (n: DiagramNode) => n.kind === "vpn" ? partId(model.network, "vpn") : selectable(n) ? n.host! : null;
  // The DMZ group is selected from its box or its title, and the network from
  // its frame's edge or title, or a home or transit network's group title (parts.ts).
  const dmzId = partId(model.network, "dmz");
  const networkId = partId(model.network, "network");
  const pick = (id: string) => (e: React.SyntheticEvent) => {
    e.stopPropagation();
    if (!justDragged.current) onSelect(id);
  };
  const selectGroup = (g: { id: string }) => (g.id === "dmz" ? pick(dmzId) : undefined);
  // A group whose title opens a part: the DMZ's its own, a home or transit network's group the network's.
  const titlePart = (g: { id: string }) => g.id === "dmz" ? dmzId : (g.id === "net" || g.id === "transit") ? networkId : null;
  const lanCidr = model.groups.find((g) => g.id === "lan")?.cidr;

  // What the hovered node touches: its edges and the nodes at their other ends.
  const near = useMemo(() => {
    if (!hoverNode) return null;
    const nodes = new Set([hoverNode]);
    const edges = new Set<number>();
    model.edges.forEach((e, i) => {
      if (e.from === hoverNode || e.to === hoverNode) {
        edges.add(i);
        nodes.add(e.from);
        nodes.add(e.to);
      }
    });
    return { nodes, edges };
  }, [hoverNode, model.edges]);

  // Everything inside the zoomed <g>, kept apart from the transform so a
  // zoom or pan doesn't rebuild it.
  const content = useMemo(() => {
    const isHot = (edges: number[]) => edges.some((i) => hoverEdge === i || !!near?.edges.has(i));
    // A trace is lit by its edges, and by hovering what it serves: a drop by its host, a bus and its
    // feed by any host in the group (the path from the host to its router).
    const hoverGroup = hoverNode ? model.nodes.find((n) => n.id === hoverNode)?.group ?? null : null;
    const traceClass = (t: { zone: string; edges: number[]; node?: string; group?: string; kind?: string; vpn?: boolean }) => {
      const hot = isHot(t.edges) || (!!t.node && hoverNode === t.node) || (!!t.group && t.group === hoverGroup);
      return `g-trace kind-${t.kind ?? "link"} zone-${t.zone}${t.vpn ? " vpn" : ""}${hot ? " hot" : ""}${near && !hot ? " dim" : ""}`;
    };
    const hoverTrace = (edge: number) => edge >= 0 ? {
      onMouseEnter: () => setHoverEdge(edge), onMouseLeave: () => setHoverEdge(null),
    } : {};
    const marker = (t: Trace) => (t.kind === "link" || !t.last ? undefined : `url(#${uid}-${t.kind})`);
    // What a trace says: its edge's lines, or for merged edges how many.
    const textOf = (t: { edges: number[]; kind: DiagramEdge["kind"] }) =>
      t.edges.length > 1 ? `${t.edges.length} ${t.kind === "blocked" ? "blocked" : t.kind === "uses" ? "uses" : "flows"}` : edgeLabel(model.edges[t.edges[0]]);
    // Edge labels (labels.ts): links' always (not at level 1), a flow's while it's lit.
    const { shown, at: labelAt } = layoutLabels(model, net.traces, boxes, {
      level, hot: isHot,
      width: (l) => measure.width(textOf(l), FONTS.label) + 12,
      titleWidth: (text) => measure.width(text, FONTS.group),
    });

    return (
      <>
        {frame && (
          <g className={`g-frame live${selected === networkId ? " selected" : ""}`} transform={`translate(${frame.x},${frame.y})`}>
            <rect className="g-frame-hit" width={frame.w} height={frame.h} rx={14} onClick={pick(networkId)} />
            <rect className="g-frame-line" width={frame.w} height={frame.h} rx={14} />
          </g>
        )}
        {model.groups.map((g) => {
          const b = boxes.get(g.id);
          if (!b) return null;
          return (
            <g key={g.id} className={`g-group group-${g.id}${dropClass(g.id)}${g.id === "dmz" ? " live" : ""}${
                 g.id === "dmz" && selected === dmzId ? " selected" : ""}`} transform={`translate(${b.x},${b.y})`}>
              <rect width={b.w} height={b.h} rx={10} onClick={selectGroup(g)} />
            </g>
          );
        })}
        {net.buses.map((bus) => {
          const d = `M${bus.x1},${bus.y} H${bus.x2}`;
          return (
            <g key={`bus${bus.group}`} className={`${traceClass({ zone: bus.zone, edges: bus.edges, group: bus.group })} g-bus`} {...hoverTrace(bus.edge)}>
              {bus.edge >= 0 && model.edges[bus.edge].lines.length > 0 && <title>{edgeLabel(model.edges[bus.edge])}</title>}
              <path className="g-edge-hit" d={d} />
              <path className="g-trace-under" d={d} />
              <path className="g-trace-line" d={d} />
            </g>
          );
        })}
        {net.traces.map((t) => {
          const d = pathOf(t.route.points);
          return (
            <g key={t.id} className={traceClass(t)} {...hoverTrace(t.edge)}>
              {t.edge >= 0 && model.edges[t.edge].lines.length > 0 && (
                <title>{t.edges.map((i) => edgeLabel(model.edges[i])).join("\n")}</title>
              )}
              <path className="g-edge-hit" d={d} />
              <path className="g-trace-under" d={d} />
              <path className="g-trace-line" d={d} markerEnd={marker(t)} />
            </g>
          );
        })}
        {/* Group titles above the traces that cross them, with a halo of the canvas. */}
        {frame && (
          <g className="g-frame-text live" transform={`translate(${frame.x},${frame.y})`} tabIndex={0} role="button"
             aria-pressed={selected === networkId} aria-label={`Settings of network ${model.network}`}
             onClick={pick(networkId)}
             onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(networkId)(e); } }}>
            <title>Open the network's settings</title>
            <text x={16} y={26} className="g-group-title">
              {cut(`${model.network}${lanCidr ? ` · ${lanCidr}` : ""} · settings`, frame.w - 32, FONTS.group)}
            </text>
          </g>
        )}
        {model.groups.map((g) => {
          const b = boxes.get(g.id);
          if (!b) return null;
          return (
            <g key={`t${g.id}`} className={`g-group-text group-${g.id}${dropClass(g.id)}${titlePart(g) ? " live" : ""}`}
               transform={`translate(${b.x},${b.y})`}
               {...(titlePart(g) ? {
                 tabIndex: 0, role: "button", "aria-pressed": selected === titlePart(g),
                 "aria-label": g.id === "dmz" ? `DMZ of ${model.network}${g.cidr ? `, ${g.cidr}` : ""}${g.bridge ? ` on ${g.bridge}` : ""}, ${
                   g.hosts?.length ?? 0} host${g.hosts?.length === 1 ? "" : "s"}` : `Settings of network ${model.network}`,
                 onClick: pick(titlePart(g)!),
                 onKeyDown: (e: React.KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(titlePart(g)!)(e); } },
               } : { "aria-hidden": true })}>
              {g.lines.map((l, i) => (
                <text key={i} x={14} y={24 + i * LINE_H} className={i === 0 ? "g-group-title" : "g-line"}>
                  {cut(l, b.w - 28, i === 0 ? FONTS.group : FONTS.line)}
                </text>
              ))}
            </g>
          );
        })}
        {model.nodes.map((n) => {
          const b = boxes.get(n.id);
          if (!b) return null;
          return (
            <GraphNode key={n.id} node={n} box={b} host={n.host ? byHost.get(n.host) : undefined} known={known}
                       activity={n.host ? activity?.get(n.host) : undefined}
                       mark={n.host ? marks?.get(n.host) : undefined}
                       markTitle={n.host ? markTitles?.get(n.host) : undefined}
                       extra={`${dropClass(n.id)}${matches?.has(n.id) ? " match" : ""}${dragPin?.id === n.id ? " moving" : ""}${
                         overlay && n.kind === "host" && n.host ? ` ov-${lastDeploy?.get(n.host) ? (lastDeploy.get(n.host)!.ok ? "ok" : "failed") : "never"}` : ""}`}
                       last={n.host ? lastDeploy?.get(n.host) : undefined}
                       onDragStart={onPinsChange ? startNodeDrag : undefined}
                       onMenu={hasMenu && n.host && selectable(n) ? (x, y) => openMenu(n.host!, x, y) : undefined}
                       level={level} selected={selectId(n) !== null && selectId(n) === selected} dim={(!!near && !near.nodes.has(n.id)) || (!!matches && !matches.has(n.id))}
                       onActivate={activate} onHover={setHoverNode} />
          );
        })}
        {net.ports.map((p) => {
          // The router's interfaces are named on their links' labels; hosts' NICs only at full detail.
          const label = (p.role === "nic" ? level === 3 : p.role === "out" && level >= 2) && p.label;
          return (
            <g key={p.id} className={`g-port zone-${p.zone}${near && !near.nodes.has(p.node) ? " dim" : ""}`} aria-hidden="true">
              <rect className="g-jack" x={p.x - 6} y={p.y - 3} width={12} height={6} rx={1.5} />
              {label && <text className="g-port-label" x={p.x + 9} y={p.side === "top" ? p.y - 6 : p.y + 13}>{label}</text>}
            </g>
          );
        })}
        {shown.map(([key, l]) => {
          const at = labelAt.get(key);
          if (!at) return null;
          const text = textOf(l);
          const w = measure.width(text, FONTS.label) + 12;
          return (
            <g key={`l${key}`} className={`g-edge-label kind-${l.kind}${near && !isHot(l.edges) ? " dim" : ""}`}
               transform={`translate(${at[0]},${at[1]})`} aria-hidden="true">
              <rect x={-w / 2} y={-10} width={w} height={20} rx={4} />
              <text textAnchor="middle" y={4}>{text}</text>
            </g>
          );
        })}
      </>
    );
    // activate only closes over onSelect, a state setter on the page.
  }, [model, boxes, frame, byHost, known, selected, near, hoverEdge, hoverNode, uid, activity, marks, markTitles, drop, matches, dragPin, overlay, lastDeploy, hasMenu, onPinsChange, pins, showUses, fonts, level, net]);

  return (
    <div className="graph network-graph" ref={boxRef}>
      <svg ref={svgRef} className="graph-svg" role="group" tabIndex={0}
           aria-label={`Topology of ${model.network}. Arrow keys pan, plus and minus zoom, 0 fits.`}
           onKeyDown={onKey} onClick={() => onSelect(null)}>
        <defs>
          <marker id={`${uid}-flow`} className="g-marker-flow" viewBox="0 0 10 10" refX={9} refY={5}
                  markerWidth={8} markerHeight={8} orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" />
          </marker>
          <marker id={`${uid}-blocked`} className="g-marker-blocked" viewBox="0 0 10 10" refX={5} refY={5}
                  markerWidth={9} markerHeight={9} orient="auto">
            <path d="M5,0 L5,10" />
            <path d="M1,2 L9,8 M1,8 L9,2" />
          </marker>
          <marker id={`${uid}-uses`} className="g-marker-uses" viewBox="0 0 10 10" refX={9} refY={5}
                  markerWidth={8} markerHeight={8} orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10" />
          </marker>
          {/* The canvas grid: a dot every GRID diagram units, moved and scaled with the zoom. */}
          <pattern id={`${uid}-grid`} width={GRID} height={GRID} patternUnits="userSpaceOnUse"
                   patternTransform={transform.toString()}>
            <circle className="g-grid-dot" cx={GRID / 2} cy={GRID / 2} r={1.1} />
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill={`url(#${uid}-grid)`} aria-hidden="true" />
        {/* Nothing is drawn until the text can be measured in the map's fonts. */}
        <g className={`g-level-${level}`} transform={transform.toString()}>{fonts > 0 && content}</g>
      </svg>
      {/* Panels fixed on the canvas (docs/plans/completed/NETWORK-MAP-LOOK.md 2.5), HTML over the SVG like the minimap. */}
      <MapTitle model={model} selected={selected === partId(model.network, "network")}
                onOpen={() => onSelect(partId(model.network, "network"))} />
      <div className="map-side" ref={sideRef}>
        <MapNetworks model={model} />
        <MapLegend model={model} uid={uid} uses={showUses} marks={marks} />
      </div>
      <div className="graph-controls">
        <button type="button" onClick={() => zoomBy(1.25)} title="Zoom in (+)" aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoomBy(0.8)} title="Zoom out (−)" aria-label="Zoom out">−</button>
        <button type="button" onClick={fit} title="Fit the whole network (0)">Fit</button>
        {lastDeploy && (
          <button type="button" aria-pressed={overlay} onClick={() => setOverlay(!overlay)}
                  title="Colour hosts by their last deploy from this UI: green succeeded, red failed, grey none">Last deploy</button>
        )}
        {hasUses && (
          <button type="button" aria-pressed={showUses}
                  onClick={() => setShowUses((s) => { localStorage.setItem("nixlab.showUses", s ? "hidden" : "shown"); return !s; })}
                  title="Show or hide what each host uses (its uses: entries)">Uses</button>
        )}
        <label className="graph-detail" title="How much each card shows. Auto changes it with the zoom.">
          <span>Detail</span>
          <select value={detail} onChange={(e) => {
            const v = e.target.value as Detail;
            localStorage.setItem(DETAIL_KEY, v);
            focusRef.current = null;
            setDetail(v);
          }}>
            <option value="auto">Auto</option>
            <option value="compact">Compact</option>
            <option value="full">Full</option>
          </select>
        </label>
        {onPinsChange && Object.keys(pins).length > 0 && (
          <button type="button" onClick={() => { onPinsChange({}); moved.current = false; }}
                  title="Put every host back in its place in the grid">Re-layout</button>
        )}
      </div>
      <div className="graph-search">
        <input ref={searchRef} type="search" placeholder="Search ( / )" value={query} aria-label="Search the hosts"
               onChange={(e) => setQuery(e.target.value)}
               onKeyDown={(e) => {
                 if (e.key === "Escape") { setQuery(""); e.currentTarget.blur(); }
                 if (e.key === "Enter" && matches?.size) {
                   const first = model.nodes.find((n) => matches.has(n.id) && (selectable(n) || opensNetwork(n)));
                   if (first) activate(first);
                 }
               }} />
        {matches && <span className="muted small">{matches.size} match{matches.size === 1 ? "" : "es"}</span>}
      </div>
      {overlay && (
        <ul className="legend graph-legend" aria-label="Last deploy">
          <li><span className="swatch ov-ok" /> succeeded</li><li><span className="swatch ov-failed" /> failed</li>
          <li><span className="swatch ov-never" /> none from this UI</li>
        </ul>
      )}
      {menu && menuFor && <HostMenu at={menu} items={menuFor(menu.hostId)} onClose={() => setMenu(null)} />}
      {all && view && !contains(view, all) && (
        <Minimap boxes={boxes} model={model} all={all} view={view} traces={net.traces}
                 onPick={(x, y) => zoomRef.current && select(svgRef.current!).call(zoomRef.current.translateTo, x, y)} />
      )}
    </div>
  );
}

function GraphNode({ node, box, host, known, selected, dim, onActivate, onHover, activity, mark, markTitle, extra = "", last, onDragStart, onMenu, level }: {
  level: Level;
  markTitle?: string;
  last?: LastDeploy;
  onDragStart?: (n: DiagramNode, e: React.PointerEvent) => void;
  onMenu?: (clientX: number, clientY: number) => void;
  activity?: HostActivity;
  mark?: Mark;
  extra?: string;
  node: DiagramNode;
  box: Box;
  host?: HostState;
  known: boolean;
  selected: boolean;
  dim: boolean;
  onActivate: (n: DiagramNode) => void;
  onHover: (id: string | null) => void;
}) {
  const state = stateOf(node, host, known);
  const card = cardOf(node);
  const live = opensNetwork(node) || selectsSomething(node);
  const label = [...node.lines, STATE_LABEL[state], mark === "added" ? "unsaved" : mark === "changed" ? "edited, unsaved"
    : mark === "pending" ? "application settings not applied" : mark === "problem" ? "has a problem in the draft" : null,
    last && `last deploy ${last.ok ? "succeeded" : "failed"} ${new Date(last.when).toLocaleString()}`,
    activity && (activity === "running" ? "a run is working on it" : activity === "ok" ? "its last run succeeded" : "its last run failed"),
    node.deploy_blocked?.length ? "deploying it stops: a use its router drops" : null]
    .filter((x, i, all) => x && all.indexOf(x) === i).join(", ");
  const cls = `g-node kind-${node.kind} shape-${node.shape} card-${card.shape} zone-${zoneOf(node)} state-${state}${selected ? " selected" : ""}${dim ? " dim" : ""}${live ? " live" : ""}${activity ? ` act-${activity}` : ""}${mark ? ` mark-${mark}` : ""}${extra}`;
  return (
    <g className={cls} transform={`translate(${box.x},${box.y})`}
       tabIndex={live ? 0 : undefined} role={live ? "button" : undefined}
       aria-label={live ? label : undefined} aria-pressed={live && selectsSomething(node) ? selected : undefined}
       onClick={(e) => { e.stopPropagation(); onActivate(node); }}
       onPointerDown={onDragStart ? (e) => onDragStart(node, e) : undefined}
       onContextMenu={onMenu ? (e) => { e.preventDefault(); e.stopPropagation(); onMenu(e.clientX, e.clientY); } : undefined}
       onKeyDown={(e) => {
         if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); onActivate(node); }
         if (onMenu && (e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey))) {
           e.preventDefault(); e.stopPropagation();
           const r = e.currentTarget.getBoundingClientRect();
           onMenu(r.left + 16, r.bottom - 4);
         }
       }}
       onMouseEnter={() => onHover(node.id)} onMouseLeave={() => onHover(null)}
       onFocus={() => onHover(node.id)} onBlur={() => onHover(null)}>
      <title>{label.replace(/, /g, "\n")}</title>
      {card.shape === "cloud"
        ? <path className="g-body" d={cloudPath(box.w, box.h)} />
        : <rect className="g-body" width={box.w} height={box.h} rx={card.shape === "pill" ? box.h / 2 : 8} />}
      {card.shape === "card" && <path className="g-band" d={bandPath(box.h)} />}
      <CardText card={card} w={box.w} state={state} dot={node.deployed !== undefined} level={level} icon={iconFor(node)} />
      {mark && (
        <g className={`g-mark mark-${mark}`} transform={`translate(${box.w - 8},${-8})`}>
          {markTitle && <title>{markTitle}</title>}
          <rect x={-pillW(MARK_TEXT[mark])} width={pillW(MARK_TEXT[mark])} height={16} rx={8} />
          <text x={-pillW(MARK_TEXT[mark]) / 2} y={11.5} textAnchor="middle">{MARK_TEXT[mark]}</text>
        </g>
      )}
      {!!node.deploy_blocked?.length && (
        <g className="g-mark mark-blocked" transform={`translate(${box.w - 8},${box.h - 8})`}>
          <rect x={-pillW(BLOCKED_TEXT)} width={pillW(BLOCKED_TEXT)} height={16} rx={8} />
          <text x={-pillW(BLOCKED_TEXT) / 2} y={11.5} textAnchor="middle">{BLOCKED_TEXT}</text>
        </g>
      )}
    </g>
  );
}

/** A card's text (card.ts): the header, then the mono lines, then the rest. Centred in a pill or the cloud. */
/**
 * A card's text (card.ts): the header — its icon (icons.ts) on a tile, name · type, then the state dot
 * and VM ID on the right — then the mono lines and the rest, under the name. A pill centres its icon and
 * name; the cloud, whose shape is its icon, centres its text.
 */
function CardText({ card, w, state, dot, level, icon }: { card: Card; w: number; state: string; dot: boolean; level: Level; icon: Icon }) {
  const rows = rowsAt(card, level);
  const centred = card.shape === "pill" || card.shape === "cloud";
  const top = card.shape === "cloud" ? CLOUD_TOP : 0;
  const pad = 14;
  const y = (row: number) => top + HEAD_Y + row * LINE_H;
  const anchor = centred ? "middle" : undefined;

  if (centred) {
    // The cloud's lobes leave less room for text than its box.
    const inner = card.shape === "cloud" ? w * 0.8 : w - 2 * pad;
    const withIcon = card.shape === "pill";
    const name = fitHeader(measure, card.name, undefined, inner - (withIcon ? ICON_GAP : 0), FONTS.title, FONTS.line).name;
    const nameW = measure.width(name, FONTS.title);
    const start = w / 2 - (nameW + (withIcon ? ICON_GAP : 0)) / 2;
    return (
      <>
        {withIcon && <CardIcon icon={icon} x={start} y={y(0) - 12} />}
        <text className="g-title" x={withIcon ? start + ICON_GAP : w / 2} y={y(0)} textAnchor={withIcon ? undefined : "middle"}>{name}</text>
        {rows.mono.map((l, i) => <text key={`m${i}`} className="g-mono" x={w / 2} y={y(1 + i)} textAnchor={anchor}>{cut(l, inner, FONTS.mono)}</text>)}
        {rows.lines.map((l, i) => (
          <text key={`l${i}`} className="g-line" x={w / 2} y={y(1 + rows.mono.length + i)} textAnchor={anchor}>{cut(l, inner)}</text>
        ))}
      </>
    );
  }

  const x = TEXT_X;
  const inner = w - x - pad;
  const vmW = card.vm ? measure.width(card.vm, FONTS.vm) : 0;
  const dotX = w - pad - (card.vm ? vmW + 10 : 4);
  const right = (card.vm ? vmW + 8 : 0) + (dot ? 14 : 0);
  const head = fitHeader(measure, card.name, card.type, w - x - pad - right, FONTS.title, FONTS.line);
  return (
    <>
      <rect className="g-icon-tile" x={8} y={y(0) - 16} width={22} height={22} rx={5} />
      <CardIcon icon={icon} x={11} y={y(0) - 13} />
      <text className="g-title" x={x} y={y(0)}>
        {head.name}
        {head.type && <tspan className="g-type">{TYPE_SEP}{head.type}</tspan>}
      </text>
      {dot && (state === "stopped"
        ? <rect className={`g-dot state-${state}`} x={dotX - 4.5} y={y(0) - 8.5} width={9} height={9} rx={1.5} />
        : <circle className={`g-dot state-${state}`} cx={dotX} cy={y(0) - 4} r={4.5} />)}
      {card.vm && <text className="g-vm" x={w - pad} y={y(0)} textAnchor="end">{card.vm}</text>}
      {rows.mono.map((l, i) => (
        <text key={`m${i}`} className="g-mono" x={x} y={y(1 + i)}>{cut(l, inner, FONTS.mono)}</text>
      ))}
      {rows.lines.map((l, i) => (
        <text key={`l${i}`} className="g-line" x={x} y={y(1 + rows.mono.length + i)}>{cut(l, inner)}</text>
      ))}
      {level === 3 && <CardSections card={card} w={w} top={sectionsTop(card, level)} />}
    </>
  );
}

/** A card's SERVICES tiles and HARDWARE line, at level 3 (card.ts gives their heights). */
function CardSections({ card, w, top }: { card: Card; w: number; top: number }) {
  const x = 12;
  let y = top;
  const out: React.ReactNode[] = [];
  if (card.services?.length) {
    out.push(<text key="sl" className="g-section" x={x} y={y + 11}>SERVICES</text>);
    y += SECTION_H;
    card.services.forEach((t, i) => {
      const tagW = measure.width(t.tag, FONTS.tag);
      const textX = 26; // past the tile's icon
      const textW = w - 2 * x - textX - tagW - 8;
      out.push(
        <g key={`t${i}`} className={`g-tile tile-${t.kind}`} transform={`translate(${x - 2},${y})`}>
          <rect width={w - 2 * x + 4} height={TILE_H} rx={5} />
          <g transform="translate(5,6) scale(1.125)"><CardIcon icon={serviceIcon(t)} x={0} y={0} /></g>
          <text className="g-tile-name" x={textX} y={13}>{cut(t.name, textW, FONTS.tile)}</text>
          <text className="g-tile-sub" x={textX} y={25}>{cut(t.sub, w - 2 * x - textX - 4, FONTS.tileSub)}</text>
          <text className="g-tile-tag" x={w - 2 * x - 4} y={13} textAnchor="end">{t.tag}</text>
        </g>,
      );
      y += TILE_H + TILE_GAP;
    });
  }
  if (card.hardware) {
    const labelW = measure.width("HARDWARE", FONTS.section) + 8;
    out.push(<text key="hl" className="g-section" x={x} y={y + 13}>HARDWARE</text>);
    out.push(<text key="hw" className="g-hardware" x={x + labelW} y={y + 13}>{cut(card.hardware, w - 2 * x - labelW, FONTS.tileSub)}</text>);
  }
  return <>{out}</>;
}

/** Where a card's text starts: past its icon tile. */
const TEXT_X = 38;
/** An icon and the gap after it, before a pill's name. */
const ICON_GAP = 22;

/** A node's icon, 16 × 16 at x, y: a glyph stroked in the zone's colour, or a brand icon (one for each mode if it has two). */
function CardIcon({ icon, x, y }: { icon: Icon; x: number; y: number }) {
  return (
    <g className="g-icon" transform={`translate(${x},${y})`} aria-hidden="true">
      {icon.kind === "glyph" ? <path d={icon.d} /> : (
        <>
          <image className={icon.dark ? "g-brand only-light" : "g-brand"} href={icon.src} width={16} height={16} />
          {icon.dark && <image className="g-brand only-dark" href={icon.dark} width={16} height={16} />}
        </>
      )}
    </g>
  );
}

/** The title panel, top left: the network's name and what kind of network it is. */
function MapTitle({ model, selected, onOpen }: { model: DiagramModel; selected: boolean; onOpen: () => void }) {
  const upstream = model.nodes.find((n) => n.kind === "upstream")?.network;
  return (
    <div className="map-panel map-title">
      <strong>{model.network}</strong>
      <span className="muted small">
        {model.type === "home" ? "Home network"
          : `${model.type === "transit" ? "Transit" : "Isolated"} network${upstream ? `, on ${upstream}` : ""}`}
      </span>
      <button type="button" className="small-button" onClick={onOpen} aria-pressed={selected}
              title="The network's settings, its security and its block as YAML">Network settings</button>
    </div>
  );
}

/** The Networks panel, top right: each zone in its colour, with its CIDR, bridge and gateway (panels.ts). */
function MapNetworks({ model }: { model: DiagramModel }) {
  const rows = useMemo(() => networkRows(model), [model]);
  if (!rows.length) return null;
  return (
    <section className="map-panel map-networks" aria-label="Networks">
      <h4>Networks</h4>
      <ul>
        {rows.map((r) => (
          <li key={`${r.zone}${r.name}`} className={`zone-${r.zone}`}>
            <span className="map-zone-name">{r.name}</span>
            {r.cidr && <code>{r.cidr}</code>}
            {r.bridge && <span className="muted"> on {r.bridge}</span>}
            {r.details.length > 0 && <div className="muted">{r.details.join(" · ")}</div>}
          </li>
        ))}
      </ul>
    </section>
  );
}

const LEGEND_KEY = "nixlab.legend";

/**
 * The Legend, under the Networks panel: each edge style on the map, drawn with the same classes, path and
 * markers as the real traces, the state dots, and the marks in use. Collapses to a button, remembered per browser.
 */
function MapLegend({ model, uid, uses, marks }: { model: DiagramModel; uid: string; uses: boolean; marks?: Map<string, Mark> }) {
  const [open, setOpen] = useState(() => localStorage.getItem(LEGEND_KEY) !== "closed");
  const toggle = () => setOpen((o) => { localStorage.setItem(LEGEND_KEY, o ? "closed" : "open"); return !o; });
  if (!open) {
    return <button type="button" className="map-legend-open" onClick={toggle} aria-expanded={false}>Legend</button>;
  }
  const has = (kind: DiagramEdge["kind"]) => model.edges.some((e) => e.kind === kind);
  const vpn = model.nodes.some((n) => n.kind === "vpn");
  const zones = [...new Set(networkRows(model).map((r) => r.zone).filter((z) => z !== "vpn"))];
  const line = (cls: string, marker?: string) => {
    const d = pathOf([[2, 7], [34, 7]]);
    return (
      <svg className="map-legend-line" width={36} height={14} aria-hidden="true">
        <g className={`g-trace ${cls}`}>
          <path className="g-trace-under" d={d} />
          <path className="g-trace-line" d={d} markerEnd={marker && `url(#${uid}-${marker})`} />
        </g>
      </svg>
    );
  };
  const dot = (state: string) => (
    <svg className="map-legend-dot" width={14} height={14} aria-hidden="true">
      {state === "stopped" ? <rect className={`g-dot state-${state}`} x={2.5} y={2.5} width={9} height={9} rx={1.5} />
        : <circle className={`g-dot state-${state}`} cx={7} cy={7} r={4.5} />}
    </svg>
  );
  const used = new Set(marks?.values() ?? []);
  const blocked = model.nodes.some((n) => n.deploy_blocked?.length);
  return (
    <section className="map-panel map-legend" aria-label="Legend">
      <div className="map-legend-head">
        <h4>Legend</h4>
        <button type="button" className="map-legend-close" onClick={toggle} aria-expanded={true} title="Hide the legend">×</button>
      </div>
      <ul>
        <li>
          <svg className="map-legend-line" width={36} height={4 + 5 * zones.length} aria-hidden="true">
            {zones.map((z, i) => {
              const d = pathOf([[2, 4 + 5 * i], [34, 4 + 5 * i]]);
              return <g key={z} className={`g-trace kind-link zone-${z}`}><path className="g-trace-line" d={d} /></g>;
            })}
          </svg>
          network link, in its zone's colour
        </li>
        {model.type === "isolated" && (
          <li>
            <svg className="map-legend-line" width={36} height={8} aria-hidden="true">
              <g className="g-frame"><path className="g-frame-line" d="M2,4 H34" /></g>
            </svg>
            the network: its edge or title opens its settings
          </li>
        )}
        {has("flow") && <li>{line("kind-flow", "flow")} allowed traffic</li>}
        {has("blocked") && <li>{line("kind-blocked", "blocked")} blocked</li>}
        {has("uses") && uses && <li>{line("kind-uses", "uses")} uses (a host's uses: entry)</li>}
        {vpn && <li>{line("kind-flow vpn zone-vpn", "flow")} VPN</li>}
        <li>{dot("running")} running</li>
        <li>{dot("stopped")} deployed, not running</li>
        <li>{dot("missing")} not deployed</li>
        <li>{dot("unknown")} state unknown</li>
        {used.has("added") && <li><span className="map-legend-mark mark-added">UNSAVED</span> in the draft, not saved</li>}
        {used.has("changed") && <li><span className="map-legend-mark">EDITED</span> changed in the draft</li>}
        {used.has("problem") && <li><span className="map-legend-mark mark-problem">PROBLEM</span> in the draft, to fix before saving</li>}
        {used.has("pending") && <li><span className="map-legend-mark">NOT APPLIED</span> settings saved, not deployed</li>}
        {blocked && <li><span className="map-legend-mark mark-blocked">WON'T DEPLOY</span> a use its router drops</li>}
      </ul>
    </section>
  );
}

/** A host's context menu. Arrow keys move, Enter picks, Esc or a click elsewhere closes. */
function HostMenu({ at, items, onClose }: { at: { x: number; y: number }; items: MenuItem[]; onClose: () => void }) {
  const ref = useRef<HTMLUListElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();
    const away = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) onClose(); };
    window.addEventListener("mousedown", away);
    return () => window.removeEventListener("mousedown", away);
  }, [onClose]);
  const move = (e: React.KeyboardEvent) => {
    const buttons = [...(ref.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? [])];
    const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "ArrowDown") { e.preventDefault(); buttons[(i + 1) % buttons.length]?.focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); buttons[(i - 1 + buttons.length) % buttons.length]?.focus(); }
    if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); onClose(); }
  };
  return (
    <ul ref={ref} className="host-menu" role="menu" style={{ left: at.x, top: at.y }} onKeyDown={move}>
      {items.map((it) => (
        <li key={it.label} role="none">
          <button role="menuitem" className={it.danger ? "danger" : undefined} disabled={it.disabled} title={it.title}
                  onClick={() => { onClose(); it.onSelect(); }}>{it.label}</button>
        </li>
      ))}
    </ul>
  );
}

const contains = (o: Box, i: Box) =>
  i.x >= o.x - 1 && i.y >= o.y - 1 && i.x + i.w <= o.x + o.w + 1 && i.y + i.h <= o.y + o.h + 1;

/** The whole network small, shown once part of it is off screen, with the part on screen outlined. A click there moves the view. */
function Minimap({ boxes, model, all, view, onPick, traces }: {
  traces: Trace[];
  boxes: Map<string, Box>;
  model: DiagramModel;
  all: Box;
  view: Box;
  onPick: (x: number, y: number) => void;
}) {
  const k = Math.min(MINI_W / all.w, MINI_H / all.h);
  const w = all.w * k;
  const h = all.h * k;
  const r = (b: Box) => ({ x: (b.x - all.x) * k, y: (b.y - all.y) * k, width: b.w * k, height: b.h * k });
  return (
    <svg className="graph-minimap" width={w} height={h} aria-hidden="true"
         onClick={(e) => {
           const at = e.currentTarget.getBoundingClientRect();
           onPick(all.x + (e.clientX - at.left) / k, all.y + (e.clientY - at.top) / k);
         }}>
      {model.groups.map((g) => boxes.get(g.id) && <rect key={g.id} className={`mini-group group-${g.id}`} {...r(boxes.get(g.id)!)} />)}
      {traces.map((t) => (
        <polyline key={t.id} className={`mini-trace kind-${t.kind} zone-${t.zone}`}
                  points={t.route.points.map(([x, y]) => `${(x - all.x) * k},${(y - all.y) * k}`).join(" ")} />
      ))}
      {model.nodes.map((n) => boxes.get(n.id) && <rect key={n.id} className="mini-node" {...r(boxes.get(n.id)!)} />)}
      <rect className="mini-view" {...r(view)} />
    </svg>
  );
}
