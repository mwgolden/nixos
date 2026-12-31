// The icon on each card (docs/plans/completed/NETWORK-MAP-LOOK.md 2.4): a host type's
// brand icon where there is one, bundled from homarr-labs/dashboard-icons
// (icons/NOTICE), else a plain glyph for its kind, drawn in the zone's
// colour. The SVGs are imported, so they're in the build: nothing is fetched
// at run time.

import type { DiagramNode } from "../api";
import caddy from "./icons/caddy.svg";
import garage from "./icons/garage.svg";
import gitea from "./icons/gitea.svg";
import grafana from "./icons/grafana.svg";
import lldapDark from "./icons/lldap-dark.svg";
import lldap from "./icons/lldap.svg";
import nginx from "./icons/nginx.svg";
import openbao from "./icons/openbao.svg";
import postgresql from "./icons/postgresql.svg";

/** A one-colour glyph: SVG path data in a 16 × 16 box, stroked in the zone's colour. */
export interface Glyph { kind: "glyph"; d: string }
/** A brand icon: a bundled SVG's URL, and another for dark mode when the logo needs one. */
export interface Brand { kind: "brand"; src: string; dark?: string }
export type Icon = Glyph | Brand;

const g = (d: string): Glyph => ({ kind: "glyph", d });

/** One glyph per node kind. */
export const GLYPHS: Record<DiagramNode["kind"], Glyph> = {
  // Two stacked units with a light each.
  host: g("M2.5 2.5h11v4.5h-11z M2.5 9h11v4.5h-11z M5 4.75h.01 M5 11.25h.01"),
  upstream_host: g("M2.5 2.5h11v4.5h-11z M2.5 9h11v4.5h-11z M5 4.75h.01 M5 11.25h.01"),
  // A box with two antennas.
  router: g("M2 9h12v4.5H2z M5 9 3.5 4 M11 9l1.5-5 M5 11.25h.01 M8 11.25h.01"),
  router_ref: g("M2 9h12v4.5H2z M5 9 3.5 4 M11 9l1.5-5 M5 11.25h.01 M8 11.25h.01"),
  // A house: the home network's own router.
  gateway: g("M2.5 8 8 3l5.5 5 M4 7v6.5h8V7 M6.75 13.5v-3.5h2.5v3.5"),
  // A globe.
  upstream: g("M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2z M2 8h12 M8 2c2.2 2 2.2 10 0 12 M8 2c-2.2 2-2.2 10 0 12"),
  // A padlock.
  vpn: g("M4 7.5h8v6H4z M5.5 7.5V5.5a2.5 2.5 0 0 1 5 0v2 M8 10v1.5"),
  // A shield with a tick: what the CA signs.
  ca: g("M8 2 13 4v4c0 3-2.2 5-5 6-2.8-1-5-3-5-6V4z M5.8 8l1.6 1.6L10.5 6.5"),
  // A hub with spokes: the transit gateway a network is attached to.
  transit: g("M8 6.25a1.75 1.75 0 1 0 0 3.5 1.75 1.75 0 0 0 0-3.5z M8 2v4.25 M8 9.75V14 M2.5 4.5l4 2.5 M13.5 4.5l-4 2.5 M2.5 11.5l4-2.5 M13.5 11.5l-4-2.5"),
  // A host across the transit gateway.
  transit_host: g("M2.5 2.5h11v4.5h-11z M2.5 9h11v4.5h-11z M5 4.75h.01 M5 11.25h.01"),
  // Two boxes joined: a network attached to the gateway.
  attachment: g("M2 2.5h5v4H2z M9 9.5h5v4H9z M4.5 6.5v5H9"),
  // A plus: an empty group's placeholder.
  empty: g("M8 4v8 M4 8h8"),
};

const brand = (src: string, dark?: string): Brand => ({ kind: "brand", src, dark });

/**
 * One icon for every host type in networks/schema/ (icons.test.ts fails when
 * a type is missing). A type whose software has no logo here gets a glyph.
 */
export const TYPE_ICONS: Record<string, Icon> = {
  garage: brand(garage),
  gitea: brand(gitea),
  gitea_runner: brand(gitea),
  ldap: brand(lldap, lldapDark),
  monitoring: brand(grafana),
  // dashboard-icons has no NATS logo: a message bus.
  nats: g("M2.5 3.5h11v7h-6.5l-3 2.5v-2.5h-1.5z M5 7h6"),
  openbao: brand(openbao),
  postgres: brand(postgresql),
  proxy: brand(caddy),
  router: GLYPHS.router,
  webserver: brand(nginx),
  // A screen on a stand.
  workstation: g("M2 3h12v8H2z M6 14h4 M8 11v3"),
  // An open notebook: JupyterHub.
  jupyter: g("M2 3.5c2-1 4-1 6 .5 2-1.5 4-1.5 6-.5v9c-2-1-4-1-6 .5-2-1.5-4-1.5-6-.5z M8 4v9"),
  // A ship's wheel, as Kubernetes is drawn: a server's hub is filled in,
  // an agent's is open.
  k3s_server: g("M8 3.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9z M8 1.5v4.5 M8 10v4.5 M1.5 8H6 M10 8h4.5 M3.4 3.4l3.2 3.2 M9.4 9.4l3.2 3.2 M12.6 3.4 9.4 6.6 M6.6 9.4l-3.2 3.2 M7 8h2 M8 7v2"),
  k3s_agent: g("M8 3.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9z M8 1.5v5 M8 9.5v5 M1.5 8h5 M9.5 8h5 M3.4 3.4l3.5 3.5 M9.1 9.1l3.5 3.5 M12.6 3.4 9.1 6.9 M6.9 9.1l-3.5 3.5"),
  // A spark: the master's centre is filled in, a worker's open, and a
  // driver's spark has an arrow out of it.
  spark_master: g("M8 1.5v4 M8 10.5v4 M1.5 8h4 M10.5 8h4 M3.4 3.4l2.4 2.4 M10.2 10.2l2.4 2.4 M12.6 3.4l-2.4 2.4 M5.8 10.2l-2.4 2.4 M7 7h2v2H7z"),
  spark_worker: g("M8 1.5v4 M8 10.5v4 M1.5 8h4 M10.5 8h4 M3.4 3.4l2.4 2.4 M10.2 10.2l2.4 2.4 M12.6 3.4l-2.4 2.4 M5.8 10.2l-2.4 2.4"),
  spark_driver: g("M6 2.5v3 M6 8.5v3 M1.5 7h3 M7.5 7h3 M3 4l1.8 1.8 M3 10l1.8-1.8 M9 4 7.2 5.8 M9.5 11.5h5 M12.5 9.5l2 2-2 2"),
  // A rabbit's head, as RabbitMQ is drawn: two tall ears over a block.
  rabbitmq: g("M3 14V7.5h10V14z M4.5 7.5V2h2v5.5 M9.5 7.5V2h2v5.5 M10 11h1"),
  // A log: stacked records, the newest one being appended.
  kafka: g("M2.5 3h11 M2.5 6.5h11 M2.5 10h7 M11.5 10h2 M2.5 13.5h4"),
  // A hub with spokes: routes between attached networks.
  transit_gateway: g("M8 6.25a1.75 1.75 0 1 0 0 3.5 1.75 1.75 0 0 0 0-3.5z M8 2v4.25 M8 9.75V14 M2.5 4.5l4 2.5 M13.5 4.5l-4 2.5 M2.5 11.5l4-2.5 M13.5 11.5l-4-2.5"),
};

/** Glyphs for the service tiles. */
export const SERVICE_GLYPHS = {
  // A globe with a lock: a web route through the proxy, or HTTP(S).
  web: g("M7 2.2a5.8 5.8 0 1 0 0 11.6 M1.6 7h7 M7 2.2c-1.9 2-1.9 9.6 0 11.6 M7 2.2c1 1 1.5 2.4 1.7 4 M10 11h5v3.5h-5z M11 11v-1a1.5 1.5 0 0 1 3 0v1"),
  // A terminal prompt.
  ssh: g("M2 3h12v10H2z M4.5 6.5 6.5 8l-2 1.5 M8 10h3"),
  // A plug: any other port.
  port: g("M5.5 2v3 M10.5 2v3 M4 5h8v2.5a4 4 0 0 1-8 0z M8 11.5V14"),
};

/** Well-known ports and the icon of what listens there. */
const PORT_ICONS: Record<number, Icon> = {
  22: SERVICE_GLYPHS.ssh, 2222: SERVICE_GLYPHS.ssh,
  80: SERVICE_GLYPHS.web, 443: SERVICE_GLYPHS.web, 8080: SERVICE_GLYPHS.web, 8443: SERVICE_GLYPHS.web,
  5432: TYPE_ICONS.postgres, 8200: TYPE_ICONS.openbao, 4222: TYPE_ICONS.nats,
  389: TYPE_ICONS.ldap, 636: TYPE_ICONS.ldap, 3890: TYPE_ICONS.ldap, 17170: TYPE_ICONS.ldap,
};

/** The palette's items (Palette.tsx): a host type's icon, or a glyph for each kind of service. */
export function paletteIcon(item: { kind: string; type?: string }): Icon {
  switch (item.kind) {
    case "vm": return TYPE_ICONS[item.type ?? ""] ?? GLYPHS.host;
    case "route": return SERVICE_GLYPHS.web;
    case "forward": return SERVICE_GLYPHS.port;
    // A shield: a DMZ host let through to the LAN.
    case "reach": return g("M8 2 13 4v4c0 3-2.2 5-5 6-2.8-1-5-3-5-6V4z M6 8h4 M8.5 6.5 10 8l-1.5 1.5");
    case "upstream_reach": return GLYPHS.upstream;
    // A second box beside the network's: a DMZ.
    case "dmz": return g("M2 4h5v8H2z M9 4h5v8H9z M7 8h2");
    case "vpn": return GLYPHS.vpn;
    // Two links of a chain: one host depends on another.
    case "use": return g("M6.5 9.5 9.5 6.5 M7 4.5l1-1a2.8 2.8 0 0 1 4 4l-1 1 M9 11.5l-1 1a2.8 2.8 0 0 1-4-4l1-1");
    default: return GLYPHS.empty;
  }
}

/** A service tile's icon: a proxy route is the web; otherwise what its port says, else a plug. */
export function serviceIcon(s: { kind: string; port: number | string }): Icon {
  if (s.kind === "route") return SERVICE_GLYPHS.web;
  return PORT_ICONS[Number(s.port)] ?? SERVICE_GLYPHS.port;
}

/** The icon for a node: its type's, else its kind's. */
export function iconFor(n: DiagramNode): Icon {
  return (n.type && TYPE_ICONS[n.type]) || GLYPHS[n.kind] || GLYPHS.host;
}
