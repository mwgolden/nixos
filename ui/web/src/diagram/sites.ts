// The sites a network's proxy serves, from the proxy routes on its hosts'
// nodes (network_diagram_model's services): what to open, and from where.
// Shown on the proxy's panel, and on each host a route goes to.

import type { DiagramModel, DiagramNode, SiteResult } from "../api";

export interface Site {
  name: string; // the route's name, a DNS label
  fqdn: string;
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
      ? [{ name: s.name, fqdn: s.fqdn, url: `https://${s.fqdn}/`, host: n.name!, port: s.port, external: s.external }] : []))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** The router's WAN address, which external routes are reached through; "" if the model doesn't say. */
export function routerWan(model: DiagramModel): string {
  const router = model.nodes.find((n) => n.kind === "router");
  return router?.interfaces?.find((i) => i.role === "wan")?.ip ?? "";
}

/** What a site's last check says, in a word or two and a tone: ok, warn or
 * bad; "" when it has never been checked. Days left as the check judges
 * them: warn under 25 (hosts renew at 30), bad under 7. */
export function siteStatus(r: SiteResult | undefined): { tone: "ok" | "warn" | "bad" | "muted"; text: string } {
  if (!r) return { tone: "muted", text: "" };
  const words: Record<string, string> = {
    refused: "refused", timeout: "no answer", error: "can't be reached", untrusted: "certificate not trusted",
    "wrong-name": "certificate for another name", expired: "certificate expired",
  };
  if (r.state === "not-checked") return { tone: "muted", text: "not checked from the UI machine" };
  if (words[r.state]) return { tone: "bad", text: words[r.state] };
  const days = r.days_left ?? null;
  const left = days === null ? "" : `, ${Math.floor(days)} day${Math.floor(days) === 1 ? "" : "s"} left`;
  const status = r.status ? `answers ${r.status}` : "answers";
  if (days !== null && days < 7) return { tone: "bad", text: `${status}${left}` };
  if ((days !== null && days < 25) || (r.status ?? 0) >= 500) return { tone: "warn", text: `${status}${left}` };
  return { tone: "ok", text: `${status}${left}` };
}
