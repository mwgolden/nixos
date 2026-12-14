// The topology view drawn as SVG, with d3 for zoom and pan: the same
// network_diagram_model and props as Topology.tsx (React Flow), which it
// replaces. React renders every element; d3-zoom only owns the pointer and
// wheel events on the <svg> and reports the transform.

import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { select } from "d3-selection";
import { zoom as d3zoom, zoomIdentity, type ZoomBehavior, type ZoomTransform } from "d3-zoom";
import { linkHorizontal, linkVertical } from "d3-shape";
import type { DiagramEdge, DiagramModel, DiagramNode, HostState } from "../api";
import { anchor, bounds, edgeLabel, layout, LINE_H, sides, type Box } from "./layout";
import { STATE_LABEL, stateOf } from "./state";
import type { HostActivity } from "../RunConsole";

const SCALE: [number, number] = [0.25, 3];
const FIT_PAD = 24;
const MINI_W = 180;
const MINI_H = 120;
const CHAR_W = 6.6; // about one character at 12px, to cut labels without measuring
const vertical = linkVertical();
const horizontal = linkHorizontal();

const cut = (text: string, width: number) => {
  const max = Math.floor(width / CHAR_W);
  return text.length > max ? text.slice(0, Math.max(1, max - 1)) + "…" : text;
};

/** Another network's router or the upstream network opens that network's page. */
const opensNetwork = (n: DiagramNode) => !!n.network && (n.kind === "router_ref" || n.kind === "upstream");
const selectable = (n: DiagramNode) => !!n.host && n.kind !== "ca";

/** The drop target under a point on the screen, among candidate node or group ids; null if none. */
export type HitTest = (clientX: number, clientY: number, candidates: Set<string>) => string | null;

interface Props {
  activity?: Map<string, HostActivity>; // hosts a run is touching (RunConsole), by host id
  marks?: Map<string, "added" | "changed">; // hosts the draft adds or changes, by host id
  drop?: { targets: Map<string, { ok: boolean }>; over: string | null } | null; // while a palette item is dragged
  hitRef?: React.MutableRefObject<HitTest | null>;
  model: DiagramModel;
  hosts: HostState[];
  known: boolean;
  selected: string | null;
  onSelect: (hostId: string | null) => void;
}

export function NetworkGraph({ model, hosts, known, selected, onSelect, activity, marks, drop, hitRef }: Props) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const boxRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const zoomRef = useRef<ZoomBehavior<SVGSVGElement, unknown> | null>(null);
  const fittedFor = useRef<string | null>(null);
  // Set once the user zooms or pans; until then the view refits when the box changes size.
  const moved = useRef(false);
  const [transform, setTransform] = useState<ZoomTransform>(zoomIdentity);
  const transformRef = useRef<ZoomTransform>(zoomIdentity);
  transformRef.current = transform;
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [hoverNode, setHoverNode] = useState<string | null>(null);
  const [hoverEdge, setHoverEdge] = useState<number | null>(null);

  const boxes = useMemo(() => layout(model), [model]);
  const all = useMemo(() => bounds(boxes.values()), [boxes]);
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
      .on("zoom", (e: { transform: ZoomTransform; sourceEvent: unknown }) => {
        if (e.sourceEvent) moved.current = true;
        setTransform(e.transform);
      });
    select(svg).call(z).on("dblclick.zoom", null);
    zoomRef.current = z;
    return () => {
      select(svg).on(".zoom", null);
      zoomRef.current = null;
    };
  }, []);

  const fit = useCallback(() => {
    const z = zoomRef.current;
    if (!z || !all || !size) return;
    const k = Math.max(SCALE[0], Math.min(1.25, (size.w - 2 * FIT_PAD) / all.w, (size.h - 2 * FIT_PAD) / all.h));
    const x = (size.w - all.w * k) / 2 - all.x * k;
    const y = (size.h - all.h * k) / 2 - all.y * k;
    moved.current = false;
    select(svgRef.current!).call(z.transform, zoomIdentity.translate(x, y).scale(k));
  }, [all, size]);

  // Fit on a new network, and when the box changes size (a panel opening
  // beside it) unless the user has moved the view; not on every reload of
  // host state.
  useEffect(() => {
    if (size && all && (fittedFor.current !== model.network || !moved.current)) {
      fittedFor.current = model.network;
      fit();
    }
  }, [model.network, size, all, fit]);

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
      Escape: () => { setHoverNode(null); onSelect(null); },
    };
    const act = keys[e.key];
    if (act && !e.altKey && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      act();
    }
  };

  const activate = (n: DiagramNode) => {
    if (opensNetwork(n)) window.location.hash = `#/networks/${n.network}`;
    else onSelect(selectable(n) ? n.host! : null);
  };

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
    const paths = model.edges.map((e, i) => {
      const a = boxes.get(e.from);
      const b = boxes.get(e.to);
      if (!a || !b) return null;
      const [sa, sb] = sides(a, b);
      const source = anchor(a, sa);
      const target = anchor(b, sb);
      const d = (sa === "top" || sa === "bottom" ? vertical : horizontal)({ source, target }) ?? "";
      return { e, i, d, mid: [(source[0] + target[0]) / 2, (source[1] + target[1]) / 2] as [number, number] };
    });
    const edgeClass = (e: DiagramEdge, i: number) =>
      `g-edge edge-${e.kind}${hoverEdge === i || near?.edges.has(i) ? " hot" : ""}${near && !near.edges.has(i) ? " dim" : ""}`;
    const marker = (e: DiagramEdge) => (e.kind === "link" ? undefined : `url(#${uid}-${e.kind})`);

    return (
      <>
        {model.groups.map((g) => {
          const b = boxes.get(g.id);
          if (!b) return null;
          return (
            <g key={g.id} className={`g-group group-${g.id}${dropClass(g.id)}`} transform={`translate(${b.x},${b.y})`}>
              <rect width={b.w} height={b.h} rx={10} />
              {g.lines.map((l, i) => (
                <text key={i} x={14} y={24 + i * LINE_H} className={i === 0 ? "g-group-title" : "g-line"}>{cut(l, b.w - 28)}</text>
              ))}
            </g>
          );
        })}
        {paths.map((p) => p && (
          <g key={p.i} className={edgeClass(p.e, p.i)}
             onMouseEnter={() => setHoverEdge(p.i)} onMouseLeave={() => setHoverEdge(null)}>
            <title>{edgeLabel(p.e)}</title>
            <path className="g-edge-hit" d={p.d} />
            <path className="g-edge-line" d={p.d} markerEnd={marker(p.e)} />
          </g>
        ))}
        {model.nodes.map((n) => {
          const b = boxes.get(n.id);
          if (!b) return null;
          return (
            <GraphNode key={n.id} node={n} box={b} host={n.host ? byHost.get(n.host) : undefined} known={known}
                       activity={n.host ? activity?.get(n.host) : undefined}
                       mark={n.host ? marks?.get(n.host) : undefined} extra={dropClass(n.id)}
                       selected={!!n.host && n.host === selected} dim={!!near && !near.nodes.has(n.id)}
                       onActivate={activate} onHover={setHoverNode} />
          );
        })}
        {paths.map((p) => {
          if (!p || !p.e.lines.length) return null;
          const show = p.e.kind === "link" || hoverEdge === p.i || near?.edges.has(p.i);
          if (!show) return null;
          const text = edgeLabel(p.e);
          const w = text.length * CHAR_W + 12;
          return (
            <g key={`l${p.i}`} className={`g-edge-label${near && !near.edges.has(p.i) ? " dim" : ""}`}
               transform={`translate(${p.mid[0]},${p.mid[1]})`} aria-hidden="true">
              <rect x={-w / 2} y={-10} width={w} height={20} rx={4} />
              <text textAnchor="middle" y={4}>{text}</text>
            </g>
          );
        })}
      </>
    );
    // activate only closes over onSelect, a state setter on the page.
  }, [model, boxes, byHost, known, selected, near, hoverEdge, uid, activity, marks, drop]);

  return (
    <div className="graph" ref={boxRef}>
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
        </defs>
        <g transform={transform.toString()}>{content}</g>
      </svg>
      <div className="graph-controls">
        <button type="button" onClick={() => zoomBy(1.25)} title="Zoom in (+)" aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoomBy(0.8)} title="Zoom out (−)" aria-label="Zoom out">−</button>
        <button type="button" onClick={fit} title="Fit the whole network (0)">Fit</button>
      </div>
      {all && view && !contains(view, all) && (
        <Minimap boxes={boxes} model={model} all={all} view={view}
                 onPick={(x, y) => zoomRef.current && select(svgRef.current!).call(zoomRef.current.translateTo, x, y)} />
      )}
    </div>
  );
}

function GraphNode({ node, box, host, known, selected, dim, onActivate, onHover, activity, mark, extra = "" }: {
  activity?: HostActivity;
  mark?: "added" | "changed";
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
  const [title, ...rest] = node.lines;
  const round = node.shape !== "box";
  const centre = node.shape === "circle";
  const live = opensNetwork(node) || selectable(node);
  const hasDot = node.deployed !== undefined;
  const textX = centre ? box.w / 2 : 12;
  const label = [...node.lines, STATE_LABEL[state], mark === "added" ? "unsaved" : mark === "changed" ? "edited, unsaved" : null,
    activity && (activity === "running" ? "a run is working on it" : activity === "ok" ? "its last run succeeded" : "its last run failed")]
    .filter((x, i, all) => x && all.indexOf(x) === i).join(", ");
  const cls = `g-node kind-${node.kind} shape-${node.shape} state-${state}${selected ? " selected" : ""}${dim ? " dim" : ""}${live ? " live" : ""}${activity ? ` act-${activity}` : ""}${mark ? ` mark-${mark}` : ""}${extra}`;
  return (
    <g className={cls} transform={`translate(${box.x},${box.y})`}
       tabIndex={live ? 0 : undefined} role={live ? "button" : undefined}
       aria-label={live ? label : undefined} aria-pressed={live && selectable(node) ? selected : undefined}
       onClick={(e) => { e.stopPropagation(); onActivate(node); }}
       onKeyDown={(e) => {
         if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); onActivate(node); }
       }}
       onMouseEnter={() => onHover(node.id)} onMouseLeave={() => onHover(null)}
       onFocus={() => onHover(node.id)} onBlur={() => onHover(null)}>
      <title>{label.replace(/, /g, "\n")}</title>
      <rect width={box.w} height={box.h} rx={round ? box.h / 2 : 8} />
      {mark && (
        <g className="g-mark" transform={`translate(${box.w - 8},${-8})`}>
          <rect x={-(mark === "added" ? 54 : 44)} width={mark === "added" ? 54 : 44} height={16} rx={8} />
          <text x={-(mark === "added" ? 27 : 22)} y={12} textAnchor="middle">{mark === "added" ? "unsaved" : "edited"}</text>
        </g>
      )}
      {hasDot && !centre && <circle className={`g-dot state-${state}`} cx={16} cy={19} r={4.5} />}
      <text className="g-title" x={hasDot && !centre ? 27 : textX} y={23} textAnchor={centre ? "middle" : undefined}>
        {cut(title ?? "", box.w - (hasDot ? 40 : 24))}
      </text>
      {rest.map((l, i) => (
        <text key={i} className="g-line" x={textX} y={23 + (i + 1) * LINE_H} textAnchor={centre ? "middle" : undefined}>
          {cut(l, box.w - 24)}
        </text>
      ))}
    </g>
  );
}

const contains = (o: Box, i: Box) =>
  i.x >= o.x - 1 && i.y >= o.y - 1 && i.x + i.w <= o.x + o.w + 1 && i.y + i.h <= o.y + o.h + 1;

/** The whole network small, shown once part of it is off screen, with the part on screen outlined. A click there moves the view. */
function Minimap({ boxes, model, all, view, onPick }: {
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
      {model.nodes.map((n) => boxes.get(n.id) && <rect key={n.id} className="mini-node" {...r(boxes.get(n.id)!)} />)}
      <rect className="mini-view" {...r(view)} />
    </svg>
  );
}
