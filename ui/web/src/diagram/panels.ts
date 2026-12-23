// What the panels on the canvas say (docs/plans/completed/NETWORK-MAP-LOOK.md 2.5).
// Pure functions, no DOM. The Networks panel takes the groups' fields
// (cidr, bridge, gateway) where the model has them, and otherwise reads the
// lines written for the diagrams: "LAN 10.1.0.0/24 on vmbr1", and the
// router's link labels for each zone's gateway ("ens19 LAN 10.1.0.1").

import type { DiagramModel } from "../api";
import type { Zone } from "./card";

export interface NetworkRow {
  zone: Zone;
  name: string; // "LAN", "DMZ", "home", "VPN"
  cidr?: string;
  bridge?: string;
  details: string[]; // "gateway 10.1.0.1", "DHCP .100 to .199"
}

/** "LAN 10.1.0.0/24 on vmbr1" → its name, CIDR and bridge. */
function parseNet(line: string): { name: string; cidr?: string; bridge?: string } {
  const m = line.match(/^(.+?) (\d+\.\d+\.\d+\.\d+\/\d+) on (\S+)$/);
  return m ? { name: m[1], cidr: m[2], bridge: m[3] } : { name: line };
}

/** Each zone of the network, upstream first. */
export function networkRows(model: DiagramModel): NetworkRow[] {
  const rows: NetworkRow[] = [];
  const up = model.nodes.find((n) => n.kind === "upstream");
  if (up) {
    const net = parseNet(up.lines[0] ?? "");
    rows.push({ zone: "upstream", name: up.network ?? net.name, cidr: net.cidr, bridge: net.bridge, details: up.lines.slice(1).filter(Boolean) });
  }
  // The router's address on each zone, from its link labels.
  const gateway = new Map<string, string>();
  for (const e of model.edges) {
    const m = e.kind === "link" ? e.lines[0]?.match(/^\S+ (LAN|DMZ) (\S+)$/) : null;
    if (m) gateway.set(m[1].toLowerCase(), m[2]);
  }
  for (const g of model.groups) {
    const net = parseNet(g.lines[0] ?? g.id);
    const zone: Zone = g.id === "net" ? "upstream" : g.id === "dmz" ? "dmz" : "lan";
    const gw = g.zone !== "home" ? g.gateway ?? gateway.get(g.id) : undefined; // a home network's line names its gateway
    const details = [...(gw ? [`gateway ${gw}`] : []), ...g.lines.slice(1).filter(Boolean)];
    rows.push({ zone, name: net.name, cidr: g.cidr ?? net.cidr, bridge: g.bridge ?? net.bridge, details });
  }
  const vpn = model.nodes.find((n) => n.kind === "vpn");
  if (vpn) {
    const [, cidr, ...rest] = vpn.lines;
    rows.push({ zone: "vpn", name: "VPN", cidr, details: rest.filter(Boolean).map((p) => `peers: ${p}`) });
  }
  return rows;
}
