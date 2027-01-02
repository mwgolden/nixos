// The sites a network's proxy serves, from the proxy routes on its hosts'
// nodes (network_diagram_model's services): what to open, and from where.
// Shown on the proxy's panel, and on each host a route goes to.

import type { DiagramModel, DiagramNode } from "../api";

export interface Site {
  name: string; // the route's name, a DNS label
  url: string; // https://<fqdn>/
  host: string; // the host it goes to
  port: number; // on that host
  external: boolean; // also through the router's WAN address, ports 443 and 80
}

const isHost = (n: DiagramNode) => n.kind === "host" && !!n.name;

/** Every proxy route on the network, by name, or only those to `host`. */
export function proxySites(model: DiagramModel, host?: string): Site[] {
  return model.nodes
    .filter((n) => isHost(n) && (host === undefined || n.name === host))
    .flatMap((n) => (n.services ?? []).flatMap((s) => s.kind === "route" && s.fqdn
      ? [{ name: s.name, url: `https://${s.fqdn}/`, host: n.name!, port: s.port, external: s.external }] : []))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** The router's WAN address, which external routes are reached through; "" if the model doesn't say. */
export function routerWan(model: DiagramModel): string {
  const router = model.nodes.find((n) => n.kind === "router");
  return router?.interfaces?.find((i) => i.role === "wan")?.ip ?? "";
}
