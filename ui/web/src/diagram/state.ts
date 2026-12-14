// A diagram node's state, shared by both topology views: empty, unknown
// (Proxmox unread, or no deployed flag), missing (not deployed), stopped
// or running.

import type { DiagramNode, HostState } from "../api";

export type NodeState = "empty" | "unknown" | "missing" | "stopped" | "running";

export function stateOf(node: DiagramNode, host: HostState | undefined, known: boolean): NodeState {
  if (node.kind === "empty") return "empty";
  if (!known || node.deployed === undefined) return "unknown";
  if (!node.deployed) return "missing";
  if (host?.status && host.status !== "running") return "stopped";
  return "running";
}

export const STATE_LABEL: Record<NodeState, string> = {
  empty: "",
  unknown: "state unknown",
  missing: "not deployed",
  stopped: "deployed, not running",
  running: "running",
};
