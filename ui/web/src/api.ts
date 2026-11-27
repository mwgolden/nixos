// The server's API (ui/server/app.py). Every call sends the session cookie;
// the server refuses anything without it.

export interface Host {
  name?: string;
  type?: string;
  vm_id?: number;
  ip?: string;
  zone?: string;
}

export interface NetworkSummary {
  name: string;
  file: string;
  valid: boolean;
  errors: string[];
  warnings: string[];
  type: string | null;
  cidr: string | null;
  upstream: string | null;
  hosts: Host[];
}

export interface Overview {
  networks: NetworkSummary[];
  errors: string[];
  warnings: string[];
  valid: boolean;
}

export interface Validation {
  name: string;
  valid: boolean;
  errors: string[];
  warnings: string[];
  other_errors: string[];
}

export interface NetworkFile extends Validation {
  file: string;
  text: string;
}

export interface DiagramNode {
  id: string;
  kind: "upstream" | "gateway" | "router" | "host" | "router_ref" | "vpn" | "ca" | "empty";
  group: string | null;
  shape: "box" | "circle" | "stadium";
  lines: string[];
  pending: boolean;
  host?: string;
  name?: string;
  type?: string;
  deployed?: boolean;
  network?: string;
}

export interface DiagramEdge {
  from: string;
  to: string;
  kind: "link" | "flow" | "blocked";
  lines: string[];
}

export interface DiagramModel {
  network: string;
  type: string;
  groups: { id: string; lines: string[] }[];
  nodes: DiagramNode[];
  edges: DiagramEdge[];
  pending: string[];
}

export interface HostState {
  id: string;
  name: string;
  type: string;
  vm_id: number;
  ip: string;
  zone: string;
  deployed: boolean | null;
  status: string | null;
}

export interface ProxmoxState {
  available: boolean;
  error: string | null;
  age: number;
}

export interface Diagram {
  name: string;
  deployed_known: boolean;
  model: DiagramModel;
  hosts: HostState[];
  proxmox: ProxmoxState;
}

export class ApiError extends Error {
  constructor(public status: number, message: string, public details: string[] = []) {
    super(message);
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { credentials: "same-origin", ...init });
  if (!response.ok) {
    let message = await response.text();
    let details: string[] = [];
    try {
      const body = JSON.parse(message);
      message = body.detail ?? message;
      details = body.errors ?? [];
    } catch {
      // plain text from the access checks
    }
    throw new ApiError(response.status, message.trim(), details);
  }
  return response.json() as Promise<T>;
}

export const api = {
  networks: () => call<Overview>("/api/networks"),
  network: (name: string) => call<NetworkFile>(`/api/networks/${encodeURIComponent(name)}`),
  diagram: (name: string, refresh = false) =>
    call<Diagram>(`/api/networks/${encodeURIComponent(name)}/diagram${refresh ? "?refresh=true" : ""}`),
  validate: (name: string, text: string) =>
    call<Validation>("/api/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, text }),
    }),
};
