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
import type { DiagramModel, DiagramNode, HostState } from "./api";
import { edgeLabel, layout, sides, type Side } from "./diagram/layout";
import { stateOf } from "./diagram/state";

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

const stateOfItem = (d: ItemData) => stateOf(d.node, d.host, d.known);

function ItemNode({ data }: NodeProps<Node<ItemData>>) {
  const state = stateOfItem(data);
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
