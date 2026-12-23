// The icon on each card (docs/plans/NETWORK-MAP-LOOK.md 2.4): a host type's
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
};

/** The icon for a node: its type's, else its kind's. */
export function iconFor(n: DiagramNode): Icon {
  return (n.type && TYPE_ICONS[n.type]) || GLYPHS[n.kind] || GLYPHS.host;
}
