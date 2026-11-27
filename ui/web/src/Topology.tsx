// The topology view: network_diagram_model (plugins/filter/network_diagram.py)
// drawn with React Flow. The layout is fixed rather than computed, because
// every network has the same shape: the upstream network, the router, then
// the LAN and DMZ with their hosts. A home network is one box with its
// gateway, hosts and the routers of isolated networks on it.

import { useMemo, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { DiagramEdge, DiagramModel, DiagramNode, HostState } from "./api";

const NODE_W = 230;
const LINE_H = 17;
const GAP_X = 24;
const GAP_Y = 28;
const PAD = 18;
const GROUP_HEAD = 50;
const ROW_GAP = 80;

const nodeHeight = (n: DiagramNode) => 22 + Math.max(n.lines.length, 1) * LINE_H;

type Side = "top" | "bottom" | "left" | "right";
const SIDES: [Side, Position][] = [
  ["top", Position.Top],
  ["bottom", Position.Bottom],
  ["left", Position.Left],
  ["right", Position.Right],
];

function Handles() {
  // A source and a target handle on each side, so an edge can leave and
  // arrive on whichever sides face each other. They're invisible.
  return (
    <>
      {SIDES.map(([side, pos]) => (
        <span key={side}>
          <Handle type="source" position={pos} id={`s-${side}`} className="topo-handle" isConnectable={false} />
          <Handle type="target" position={pos} id={`t-${side}`} className="topo-handle" isConnectable={false} />
        </span>
      ))}
    </>
  );
}

type ItemData = { node: DiagramNode; host?: HostState; known: boolean; selected: boolean };
type GroupData = { lines: string[]; id: string };

function stateOf(d: ItemData): string {
  if (d.node.kind === "empty") return "empty";
  if (!d.known || d.node.deployed === undefined) return "unknown";
  if (!d.node.deployed) return "missing";
  if (d.host?.status && d.host.status !== "running") return "stopped";
  return "running";
}

function ItemNode({ data }: NodeProps<Node<ItemData>>) {
  const state = stateOf(data);
  const [title, ...rest] = data.node.lines;
  return (
    <div
      className={`topo-node kind-${data.node.kind} shape-${data.node.shape} state-${state}${data.selected ? " selected" : ""}`}
      title={data.node.lines.join("\n")}
    >
      <Handles />
      <div className="topo-title">
        {data.node.deployed !== undefined && <span className={`dot state-${state}`} aria-hidden />}
        {title}
      </div>
      {rest.map((l, i) => (
        <div key={i} className="topo-line">{l}</div>
      ))}
    </div>
  );
}

function GroupNode({ data }: NodeProps<Node<GroupData>>) {
  return (
    <div className={`topo-group group-${data.id}`}>
      <Handles />
      {data.lines.map((l, i) => (
        <div key={i} className={i === 0 ? "topo-group-title" : "topo-line"}>{l}</div>
      ))}
    </div>
  );
}

const nodeTypes = { item: ItemNode, group: GroupNode };

interface Box { x: number; y: number; w: number; h: number }

/** Positions for every node and group, absolute. */
function layout(model: DiagramModel): Map<string, Box> {
  const boxes = new Map<string, Box>();
  const members = (g: string) => model.nodes.filter((n) => n.group === g);
  const loose = (kind: DiagramNode["kind"]) => model.nodes.find((n) => n.kind === kind && n.group === null);

  // A group's hosts go in a grid; the tallest node sets each row's height.
  function placeGroup(id: string, x: number, y: number, cols: number, first: DiagramNode[] = []) {
    const items = members(id).filter((n) => !first.includes(n));
    cols = Math.max(1, Math.min(cols, items.length || 1));
    const width = Math.max(cols * NODE_W + (cols - 1) * GAP_X, NODE_W) + 2 * PAD;
    let cy = y + GROUP_HEAD;
    for (const n of first) {
      boxes.set(n.id, { x: x + (width - NODE_W) / 2, y: cy, w: NODE_W, h: nodeHeight(n) });
      cy += nodeHeight(n) + GAP_Y + 12;
    }
    for (let r = 0; r * cols < items.length; r++) {
      const row = items.slice(r * cols, r * cols + cols);
      const rowW = row.length * NODE_W + (row.length - 1) * GAP_X;
      let cx = x + (width - rowW) / 2;
      const rowH = Math.max(...row.map(nodeHeight));
      for (const n of row) {
        boxes.set(n.id, { x: cx, y: cy, w: NODE_W, h: nodeHeight(n) });
        cx += NODE_W + GAP_X;
      }
      cy += rowH + GAP_Y;
    }
    const box = { x, y, w: width, h: cy - y - GAP_Y + PAD };
    boxes.set(id, box);
    return box;
  }

  if (model.type === "home") {
    const gw = model.nodes.find((n) => n.kind === "gateway");
    const count = members("net").length - (gw ? 1 : 0);
    placeGroup("net", 0, 0, count > 6 ? 4 : 3, gw ? [gw] : []);
    return boxes;
  }

  const up = loose("upstream");
  const router = loose("router");
  const vpn = loose("vpn");
  const ca = loose("ca");
  const top = up ? nodeHeight(up) : 0;
  const routerY = top + ROW_GAP;
  const routerH = router ? nodeHeight(router) : 0;
  const groupsY = routerY + routerH + ROW_GAP;

  const lan = placeGroup("lan", 0, groupsY, members("lan").length > 4 ? 3 : 2);
  let right = lan.x + lan.w;
  if (model.groups.some((g) => g.id === "dmz")) {
    const dmz = placeGroup("dmz", right + 60, groupsY, 2);
    right = dmz.x + dmz.w;
  }
  const mid = right / 2 - NODE_W / 2;
  if (up) boxes.set(up.id, { x: mid, y: 0, w: NODE_W, h: top });
  if (router) boxes.set(router.id, { x: mid, y: routerY, w: NODE_W, h: routerH });
  if (vpn) boxes.set(vpn.id, { x: mid - NODE_W - 80, y: routerY, w: NODE_W, h: nodeHeight(vpn) });
  if (ca) boxes.set(ca.id, { x: mid + NODE_W + 80, y: routerY, w: NODE_W, h: nodeHeight(ca) });
  return boxes;
}

/** The sides an edge leaves and arrives on: whichever face each other. */
function sides(a: Box, b: Box): [Side, Side] {
  const ac = { x: a.x + a.w / 2, y: a.y + a.h / 2 };
  const bc = { x: b.x + b.w / 2, y: b.y + b.h / 2 };
  // One box inside the other (a host and its own group): go out the top.
  const inside = (o: Box, i: Box) => i.x >= o.x && i.y >= o.y && i.x + i.w <= o.x + o.w && i.y + i.h <= o.y + o.h;
  if (inside(a, b) || inside(b, a)) return ["top", "top"];
  const verticalGap = Math.max(b.y - (a.y + a.h), a.y - (b.y + b.h));
  if (verticalGap > 0 || Math.abs(bc.y - ac.y) > Math.abs(bc.x - ac.x)) {
    return bc.y > ac.y ? ["bottom", "top"] : ["top", "bottom"];
  }
  return bc.x > ac.x ? ["right", "left"] : ["left", "right"];
}

export const edgeLabel = (e: DiagramEdge) => e.lines.join(" · ");

export function Topology({
  model,
  hosts,
  known,
  selected,
  onSelect,
}: {
  model: DiagramModel;
  hosts: HostState[];
  known: boolean;
  selected: string | null;
  onSelect: (hostId: string | null) => void;
}) {
  const [hovered, setHovered] = useState<string | null>(null);

  const { nodes, edges } = useMemo(() => {
    const boxes = layout(model);
    const byHost = new Map(hosts.map((h) => [h.id, h]));
    const nodes: Node[] = [];
    for (const g of model.groups) {
      const b = boxes.get(g.id)!;
      nodes.push({
        id: g.id, type: "group", position: { x: b.x, y: b.y }, data: { lines: g.lines, id: g.id },
        style: { width: b.w, height: b.h }, selectable: false, draggable: false, zIndex: 0,
      });
    }
    for (const n of model.nodes) {
      const b = boxes.get(n.id);
      if (!b) continue;
      const parent = n.group ? boxes.get(n.group) : undefined;
      nodes.push({
        id: n.id, type: "item", draggable: false, zIndex: 2,
        position: parent ? { x: b.x - parent.x, y: b.y - parent.y } : { x: b.x, y: b.y },
        parentId: n.group ?? undefined,
        data: { node: n, host: n.host ? byHost.get(n.host) : undefined, known, selected: !!n.host && n.host === selected },
        style: { width: b.w },
      });
    }
    const edges: Edge[] = model.edges.map((e, i) => {
      const a = boxes.get(e.from);
      const b = boxes.get(e.to);
      const [from, to] = a && b ? sides(a, b) : (["bottom", "top"] as [Side, Side]);
      const id = `e${i}`;
      return {
        id, source: e.from, target: e.to, sourceHandle: `s-${from}`, targetHandle: `t-${to}`,
        className: `topo-edge edge-${e.kind}`,
        markerEnd: e.kind === "link" ? undefined : { type: MarkerType.ArrowClosed, width: 16, height: 16 },
        label: e.kind === "link" || hovered === id ? edgeLabel(e) : undefined,
        labelBgPadding: [6, 3] as [number, number],
        labelBgBorderRadius: 4,
        // Under the nodes, so lines don't cross their text, except the
        // one under the pointer, whose label is then readable.
        zIndex: hovered === id ? 3 : 1,
        selectable: false,
      };
    });
    return { nodes, edges };
  }, [model, hosts, known, selected, hovered]);

  return (
    <div className="topology" aria-label={`Topology of ${model.network}`}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        zIndexMode="manual"
        fitViewOptions={{ padding: 0.08 }}
        minZoom={0.2}
        nodesConnectable={false}
        nodesDraggable={false}
        elementsSelectable
        proOptions={{ hideAttribution: true }}
        onNodeClick={(_, node) => {
          const d = node.data as ItemData;
          // Another network's router, or the upstream network: open it.
          if (d.node?.network && (d.node.kind === "router_ref" || d.node.kind === "upstream")) {
            window.location.hash = `#/networks/${d.node.network}`;
            return;
          }
          onSelect(d.node?.host && d.node.kind !== "ca" ? d.node.host : null);
        }}
        onPaneClick={() => onSelect(null)}
        onEdgeMouseEnter={(_, edge) => setHovered(edge.id)}
        onEdgeMouseLeave={() => setHovered(null)}
      >
        <Background gap={24} size={1} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
