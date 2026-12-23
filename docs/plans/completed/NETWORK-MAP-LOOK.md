# Plan: a network map look for the topology view

The topology view in `ui/web/src/diagram` (`NetworkGraph.tsx`, `layout.ts`) works well but looks plain. Its cards are text lines, its edges are d3 curves from side midpoints, and the only colour comes from faint tinted LAN and DMZ boxes. This plan gives it the look of the homelab network map posted to r/homelab ("My homelab network map, 30 hours in the making"), drawn with [Goblinmine/homelab-diagram](https://github.com/Goblinmine/homelab-diagram). The features of that look:

- a near-black canvas with thin borders, and Fira Sans / Fira Code type. We also make a light version of the same design, and give the whole UI a light and dark mode the user can choose (2.1);
- edges drawn like circuit-board traces: straight runs, right-angle bends with small rounded corners, parallel lanes, colour by network, width by kind, and labels set into the line;
- cables that end at **ports** drawn on the card's edge, each filled with the colour of its network;
- cards that all follow one pattern: **name** · *type*, a coloured icon, IP and FQDN in mono, then small uppercase **HARDWARE** and **SERVICES** sections laid out as tiles;
- containers that hold cards (in our case the LAN and DMZ), with a border in the zone's colour and a badge;
- a title, a **Networks** panel and a **Legend** fixed on the canvas.

We keep d3 and draw everything ourselves. homelab-diagram is a Blazor (C#) app, so it can't be a dependency and we take no code from it, only the visual ideas. It is MIT-licensed, so even its palette values can be used freely.

This is UI work plus one change to the diagram model (feature M5). It goes on its own branch, `feature/network-map-ui`, not `ui-improvements`.

## Progress

**Done (2026-12-23) and moved to completed.** Every story is done, and the user approved the look (M6.3). All decisions in [section 4](#4-decisions) were made: decision 1 on 2026-12-21, and decisions 2–5 on 2026-12-23 (the recommended option each time). Changes made on the branch after the stories are listed under [After the stories](#after-the-stories).

| Story | State | Notes |
|---|---|---|
| M1.1 | Done | Tokens under `:root[data-theme=…]`, pre-paint script in `index.html`, `ThemeSwitch` (`Theme.tsx`) in the header and on the login page, kept as `nixlab.theme`. Checked headless: System follows the OS scheme both ways, and a stored Light/Dark choice overrides it. The live OS-change listener wasn't exercised headless. |
| M1.2 | Done | Map and zone tokens on `.network-graph`, which also points the general tokens (`--surface`, `--border`, `--text`, `--accent`…) at the map palette so the overlay controls follow. Groups and nodes take their zone colour; the dot grid is a `<pattern>` moved by the zoom. `scripts/contrast.mjs` runs first in `npm run build`; it made the light `--stop` and `--missing` slightly darker (both were under 3:1). `--group-*` tokens removed. Light `--map-grid` is `#d5dbe3`, darker than the first pass, so the dots show. Checked headless on all four networks in both modes, with marks and drop targets. |
| M1.3 | Done | Fira Sans 400 and 600 (mozilla/Fira 4.202) and Fira Code 400 (tonsky/FiraCode 6.2), unchanged, with both OFL texts and a README of sources in `public/fonts/`. `@font-face` with `font-display: swap`; only `.network-graph` uses them (and sets `--mono` to Fira Code inside the map). Checked headless: both Fira Sans faces load from the UI's own `/fonts/`, the map's text is in Fira Sans, the page stays on system-ui. |
| M1.4 | Done | Vitest 5.1.2 added as a dev dependency (approved by the user 2026-12-23), `npm test`; not part of `npm run build`. `measure.ts`: `Measurer` (canvas `measureText`, cache per font and text, bisection cut on code points), `FONTS` matching the `.g-*` rules, `loadMapFonts` (1.5 s timeout, measures again when late fonts arrive). The map draws nothing until the first call. Edge label pills are measured too. 14 tests with a stub context and font set. Headless: the home routers' titles now fit in full, the long openbao line cuts at the card's padding. The skills' "no test runner" line is updated. |
| M1.5 | Done | `card.ts` (pure, 17 tests): `cardOf` reads a node's `lines` into name, type, VM ID, mono lines and the rest, `zoneOf`, `cardHeight` (used by `layout.ts`'s `nodeHeight`, so boxes and drawing agree), `fitHeader` (cuts the type before the name; a type equal to the name isn't shown), the cloud and band paths. Cards have a zone band on the left edge; addresses in Fira Code `--map-mono`; the VM ID on the right. Upstream is a cloud; VPN and CA stay pills. Each node's shape has the class `g-body`, and the state, hover, selection, drop, mark, run and overlay rules use it in place of `rect`. Stopped hosts lost their amber border (amber means DMZ now) and get a square dot instead, so state doesn't read from colour alone. Event handlers are unchanged; checked headless with a selected card and with marks, on all four networks in both modes. Hover and keyboard focus weren't exercised headless. |
| M1.6 | Done | `card.ts`: `Level`, `levelFor(k, now)` (thresholds 0.6 and 1.2, ±0.05 slack; a jump past both lands where k says), `rowsAt` (1: header; 2: addresses and port lines; 3: everything, tiles from M5). `layout(model, level)`; NetworkGraph keeps a layout per level and draws the current one in `g.g-level-N`. When the level changes the view is shifted so the card nearest the pointer (or the middle, for buttons and keys) stays put: measured within 1px in headless Chrome, zooming in and out across a level on `lab`. Fit sizes from level 2 and centres the level it lands on. **Changed from the plan:** the minimap draws the current level, not level 2, so its view box and click-to-move stay correct. Detail lock (Auto / Compact / Full) in the controls, kept as `nixlab.detail`. Tests: levels, rows and a new `layout.test.ts` (heights by level, x the same at every level, cards inside groups, pins kept at every level); 41 in all. |
| M1.7 | Done | Map outcome tokens for both modes (`--map-ok`, `--map-warn`, `--map-bad`, their `-bg`, `--map-new-bg`); inside `.network-graph` the page's `--ok`/`--warn`/`--bad` and `-bg` point at them, so marks, the run outlines, the overlay and its legend swatches follow, and the contrast check covers them (it made the light `--map-mono` slightly darker, `#0860c8`, for 4.5:1 on chips). Mark pills: uppercase 9.5px SemiBold, widths measured (`FONTS.mark`). Drop targets get a wash when hovered. The overlay adds an outline (2px for failed) and the legend swatches match. Checked headless in both modes with a draft (unsaved, edited, not applied, won't deploy), a stand-in run (running, ok, failed), the overlay and a drag. A mark's outline still wins over a run outcome's on the same host, as before. |
| M1.8 | Done | No code change was needed: every map colour is a token and nothing in the map reads the mode. Checked headless on `lab`, zoomed in to level 3 with postgres selected, switching dark → light and light → dark: the zoom transform, the level, the selection and every card's position are unchanged and only the colours change. The rule is written in `NetworkGraph.tsx`'s header comment. |
| M2.1 | Done | `portsOf(model, boxes)` in `layout.ts` (after pins, so ports follow a moved host): router WAN on top, LAN and DMZ below (LAN centred without a DMZ), named from the link edges' labels until M5.3; a NIC on the top edge of each host and other network's router; the upstream cloud's bridge and the home gateway on their bottom edges; one bus per group under its title (`BUS_Y`), fed by the router's port, or for a home network between the gateway and the hosts. `GROUP_HEAD` 50 → 62 for the bus. **Changed from the plan:** hosts' jacks are labelled `ens18`, the NIC name every VM has (`modules/network.nix.j2`), not `eth0`. 7 tests: ports on their card's edge for all three shapes, the router's names and sides, the buses, the home bus, a pinned host. Nothing is drawn with them yet (M2.3). |
| M2.2 | Done | `route.ts`, pure: `route(wires)` takes wires as two ends (point and direction) with an optional band and pinned flag. A wire whose ends face each other across a gap runs down, across in a lane, and down; wires whose bands overlap by at least `LANE_GAP` share a channel and get a lane each, ordered so wires heading the same way never cross; a pass then moves any lane that still meets another of a different channel. A pinned end, ends that don't face each other, or too small a gap get a three-segment elbow. `pathOf` rounds corners (radius 8, less on short runs); `simplify` and `longestSegment` (for M2.5). 15 tests, no DOM: orthogonal paths with exact ends, distinct lanes inside the channel, no crossings for same-direction wires, no shared lanes, bands kept, the fallbacks. Not drawn yet (M2.3). |
| M2.3 | Done | `traces.ts` (`linkTraces`): the link edges as traces between ports. Upstream → router WAN; router LAN/DMZ → its group's bus (lane kept between the router and the group); a drop from the bus to each jack, straight when clear, otherwise from the nearest gap beside the cards in the way, turning above the jack's row. On a home network the gateway feeds the bus, and each drop draws its own gateway → host link. Buses are trimmed to their drops and feed; inset 8px so a drop can pass the first column. Drawn solid in the zone colour over a 9px knock-out stroke of the canvas; jacks on the card edges; port labels from level 2 (router) and level 3 (hosts). Hovering a host lights its drop; a link label sits on its trace's longest run. 8 tests (no trace through any card, a drop to every jack, feeds enter from above, home drops keep their edges, the dragged-host fallback); the no-card check fails if drops ignore the cards in the way. Seen on `lab`, `workstation-lab` and `home`. Left for M2.5: a port label can sit under a trace (the DMZ feed over `ens20 DMZ`), and the router's port labels repeat the start of the link labels. |
| M2.4 | Done | `networkTraces` routes every edge in one pass, so link and flow lanes never share a line. Flow, blocked and uses ends take slots (10px apart) along the facing top or bottom edge, clear of jacks and the bus feed, ordered by the far end's x. An edge with ends above and below the router goes through it as two pieces (in at the top, out at the bottom; the marker only on the last). Ends on one tier (DMZ → LAN, the VPN → the router) run side to side: straight where the cards overlap, else turning in the gap. Below level 3, edges of a kind between the same pair merge into one trace, labelled "N flows", with every edge in its tooltip. Styles: flow solid 1.6px with an arrow, blocked dotted red with the cross, uses dash-dot, VPN dotted purple; all over a 7.5px knock-out. The d3-shape curves are gone (`d3-shape` is no longer imported; the dependency is still in `package.json`). 7 tests on lab's real edges: no two edges on one line at levels 2 and 3 (the check fails if the slots are shared), no flow through a card, the router pieces, merging, the VPN and the Uses toggle. Seen on `test`, `lab` and `workstation-lab`. For M2.5: link labels collide on `test`, and traces into a group cross its title. |
| M2.5 | Done | `labels.ts`: `placeLabels` puts each pill on its trace's runs, longest first, trying the middle and then out towards the ends, and takes the first spot that clears earlier labels, the cards and the group titles (or the one that overlaps least, so a label is never lost); `layoutLabels` collects an edge's runs across its pieces, shows links' labels always and a flow's while lit, links first, none at level 1. Pills are on the canvas colour (link text full, others muted). Group titles moved to a layer above the traces, and they and port labels have a halo of the canvas. The router's port labels are gone, since the link labels name the interfaces. 8 tests: placement, and no two labels over each other at level 2 on lab, an isolated network, home and one without a DMZ, also with each flow lit in turn (fails if labels stay at the middle). Seen on all four networks. |
| M2.6 | Done | Dragging coalesces pointer moves to one layout and route per animation frame; the dragged host's traces fall back to elbows and stay attached. Hovering a host lights its drop, its group's bus and the router feed (the path to its router); a bus carries all the links it stands for (a home bus: every gateway → host link), so hovering the gateway lights the whole tree. The minimap draws the traces thinly. 3 tests: every trace of a dragged host still ends on its edge wherever it's dropped, the links a bus carries, the group of a feed. Checked headless: hovering gitea and the home gateway, and mid-drag of proxy. Headless Chrome's virtual time stops producing frames, so the mid-drag check stood in a 16 ms timer for `requestAnimationFrame` (harness only); a drag released without the stand-in lands where expected. |
| M3.1 | Done | `icons.ts`: `GLYPHS`, one 16 × 16 stroked glyph per node kind (server, router, house for the home gateway, globe, padlock for the VPN, shield for the CA, plus for an empty group), and `iconFor(node)`. Cards show the icon on a 22px chip tile in the zone colour, then name · type; the state dot moved to the right, beside the VM ID, as in the card sketch (2.2). Pills put the icon before their centred name; the cloud has none (its shape is the icon). Glyphs of a not-deployed node are in `--missing`. The contrast check now covers the zone colours and `--missing` on chips (3:1); it made the light map's `--missing` `#77818e`. 2 tests (a glyph for every kind; points inside the box). |
| M3.2 | Done | Nine SVGs from homarr-labs/dashboard-icons (commit `a3b1928`, Apache-2.0) in `src/diagram/icons/`, unchanged, with `NOTICE` (sources, the type each serves, trademarks) and the licence text; scanned for scripts, handlers and external references (none). `TYPE_ICONS` covers every schema type: Garage, Gitea (gitea and gitea_runner), lldap (with its `-dark` variant for dark mode), Grafana (monitoring), OpenBao, PostgreSQL, Caddy (proxy), nginx (webserver); router, nats and workstation get glyphs (dashboard-icons has no NATS logo). Brand icons are imported, so in the build (small ones inlined), and drawn with `<image>`, faded when not deployed. 3 tests read `networks/schema/*.json` through `import.meta.glob`: the test fails when a schema type has no entry (checked by removing nats). Seen on lab in both modes and home. |
| M3.3 | Done | `serviceIcon` in `icons.ts`: a proxy route is the web (globe with a lock); otherwise the port picks it: 22 and 2222 SSH (a prompt), 80, 443, 8080 and 8443 web, 5432 PostgreSQL, 8200 OpenBao, 4222 NATS, 389, 636, 3890 and 17170 lldap; anything else a plug. `SERVICE_GLYPHS` are our own. Tiles carry their proto and port (`tileOf`) and draw the icon at their left. 2 tests. Seen at level 3 on the lab draft (git route, a 2222 forward, the proxy's 443 and 80). Done after M5.4, whose tiles it needs. |
| M4.1 | Done | `MapTitle`, top left: the network's name and "Home network" or "Isolated network, on <upstream>", on a `.map-panel` (HTML over the SVG, fixed to the view). The last-deploy key moved below it. Fit now leaves a 64px band at the top for the panels, so the title doesn't cover the top row at Fit. Clear of the minimap (bottom right) and the palette (outside the canvas). Seen on lab (with the overlay) and home. |
| M4.2 | Done | `panels.ts` `networkRows`: upstream (from its node), each group (its lines, with the gateway from the router's link labels) and the VPN (CIDR, peers), until M5.3's fields. `MapNetworks`, top right under the search box: each zone's name in its colour, CIDR in mono, bridge, and gateway and DHCP under them; hidden below 700px wide. Zone colours on panels are now held to 4.5:1 (they pass). 3 tests (isolated with a DMZ and a VPN, home, an unreadable line). Seen on workstation-lab and home; on home at Fit it overlaps the network box's top-right corner, which repeats the group title. |
| M4.3 | Done | `MapLegend`, under Networks in a right-hand column: the link colours of the zones present, then each edge style on the map (flow, blocked, uses while shown, VPN), drawn with `pathOf`, the trace classes and the real markers; the four state dots; and the marks in use (unsaved, edited, not applied, won't deploy). Collapses to a Legend button, kept as `nixlab.legend`. It replaces the legend the network page drew under the map (`App.tsx`), whose dashed flow lines no longer matched. Fit keeps the column's width clear on boxes over 900px. Seen on workstation-lab (with a draft and a blocked host) and lab. |
| M5.1 | Done | `network_diagram_model` gives hosts, the router, `router_ref` and `upstream_host` nodes `vm_id`, `ip`, `fqdn` (`dns_name`, or the first `names` entry on a home network), `type`, `zone` (as in the file) and `ports` (`[{proto, port}]` from `_service_ports`); a `router_ref`'s `ip` is its WAN address. `lines` are unchanged and the golden Markdown files still match byte for byte. 5 tests in `tests/test_diagram.py` (`Fields`); `test_upstream_reach` compares a whole node, so its expected value has the new fields. Full suite: 1626 tests pass. |
| M5.2 | Done | `services` on host-like nodes: proxy routes to it (`route`: name, port, fqdn, external), port forwards to it (`forward`: name, proto, lan port, wan port) and DMZ access to it (`reach`: from, proto, port), leaving out a DMZ rule that only carries a proxy route, as the edges do. `hardware`: `cpu`, `cores`, `memory_mb`, `data_disk_gb` and `template` as the network file sets them, `None` where unset. **Changed from the plan:** no root-disk size and no filled-in defaults. An unset size keeps the VM's own (its template's), which the files don't know, so the card will say so rather than guess. 7 tests (`ServicesAndHardware`): routes, forwards, DMZ access, no repeats for routes, sizes as set, unset sizes, a host with none. Golden files unchanged; full suite passes. |
| M5.3 | Done | The router node has `interfaces`: `[{name, role, ip, bridge}]` for WAN, LAN and, with a DMZ, DMZ. The names come from `ROUTER_NICS`, matching `roles/router/files/configuration.nix`, and the link labels now use the same constant (same text). Groups have `zone` (home, lan or dmz), `cidr`, `bridge`, `gateway` and `dhcp` (`{start, end}`, or `None` when no router there serves it, as on a home network). 4 tests (`RouterAndGroups`): home, isolated without a DMZ, with a DMZ, link labels naming the same interfaces. Golden files unchanged; full suite passes. |
| M5.4 | Done | `api.ts`: the node fields (`vm_id`, `ip`, `fqdn`, `zone`, `ports`, `services`, `hardware`, the router's `interfaces`) and `DiagramGroup`'s, all optional. `cardOf` reads the lines, then takes the fields where present (VM ID, address, FQDN, service tiles via `tileOf`, `hardwareText`); without them it is as before. Level 3 adds the FQDN under the address and the SERVICES tiles (name, a line about it, proto/port tag) and the HARDWARE line, which says "template size" for what the file leaves unset; `sectionsHeight` keeps layout and drawing in step. The Networks panel takes the groups' CIDR, bridge and gateway, and the router's ports their names from `interfaces`, when present. 6 tests. Seen at full detail on the live lab model and on a draft preview (gitea given cores, memory and an `expose:`, through the same `Networks.diagram(text=…)` path the preview endpoint uses): the tiles and hardware come from the draft. |
| M6.1 | Done | `ui/README.md`: the Theme switch, before Topology; the Topology section on zone colours and line styles, cards and detail levels with the Detail lock, cables and jacks, labels and merged flows, and the panels and legend; the Layout table names the diagram's modules, the fonts and `Theme.tsx`; Working on the front end has `npm test` and the contrast check in `npm run build`. |
| M6.2 | Done | `d3-network-diagram`: the pure modules (`card`, `layout` with `portsOf`, `route`, `traces`, `labels`, `measure`, `icons`, `panels`) and their tests; the model's structured fields; node size from `cardHeight`, text from `measure.ts`; a new Look section (the map tokens, colour means zone, the table of element styles, `.g-body`, the canvas legend); `Topology.tsx` references gone. `ui-frontend`: tokens under `:root[data-theme]`, the Theme switch, the contrast check in the build, the `--map-*`/`--zone-*` tokens in place of `--group-*`. |
| M6.3 | Done | 24 screenshots (home, lab, workstation-lab, `examples/test.yaml` × levels 1–3 × light and dark) taken headless with a stand-in Proxmox, each checked to be drawn at its level. Taking them found a bug, fixed here: with Detail locked to Full, Fit sized the view from level 2, so the map overflowed the canvas; Fit now sizes from the locked level (Auto still uses level 2). The user approved the look on 2026-12-23. | On the first review (2026-12-23) the user approved the map's look and asked for the palette beside it to match: it now has the `.network-graph` tokens and fonts, section labels in the map's section colour, each item a small card with its icon on a chip tile (`paletteIcon`: the host type's logo, or a glyph for each kind of service) and its name in Fira Sans; the drag ghost matches. Seen in both modes beside the lab map.

### After the stories

The user asked for these on the same branch, after reviewing the map in the running UI:

- **Network page tabs:** Topology, Hosts and connections, and Recent runs are tabs, and the network file's full YAML is gone from the page (Edit shows it). On Hosts and connections a host's row opens its panel under it, as an accordion, apart from the topology's selection.
- **Header:** items keep to one line; the account is at the top right, and OpenBao and Allow destroy are a centred second row.
- **Dark only:** this replaces the System/Light/Dark switch of 2.1 and M1.1. `index.html` sets `data-theme="dark"`, the switch and its pre-paint script are gone, and the page background has a faint grain and glow. The light values stay in `styles.css`, still checked by `scripts/contrast.mjs`, so light mode can come back.
- **One page width:** every page is as wide as a network's (1600px).
- **The login's code counts for the session** (`LOGIN_STEPS_UP` in `ui/server/access.py`): destroys, unsealing, secrets, accounts and the remote no longer ask for a fresh code, and the pages drop their code fields. With it off, the five-minute step-up applies as before.

The user tested in the running UI: the network page's tabs and the accordion, the pages without their code fields, and hover, focus and dragging in a real browser.

## 1. What exists

- **Model.** `network_diagram_model` in [plugins/filter/network_diagram.py](../../../plugins/filter/network_diagram.py) gives `groups`, `nodes` and `edges`. A node's `lines` are pre-formatted strings (`"gitea, VM 102"`, `"gitea, 10.0.1.12"`, ports, `"not deployed"`). The same model writes the Markdown and Mermaid diagrams on deploy, so `lines` must stay. The server serves it from `ui/server/networks.py`, and a draft's version from `POST /api/networks/{name}/diagram/preview`. Tests: `tests/test_diagram.py`.
- **Edges.** `link` goes up → router and router → `lan` / `dmz`, which is **to the group, not each host**. `flow` covers routes, port forwards, reach rules, VPN, certificates and outbound NAT. `blocked` and `uses` are drawn too, `uses` behind a toggle.
- **Layout.** Fixed tiers (`layout.ts`): upstream (plus the upstream hosts it reaches), then the router (VPN and CA beside it), then LAN and DMZ as grids of 230px-wide cards. Home networks are one box. Dragged positions are kept in `<name>.layout.json` (`applyPins`).
- **Drawing.** SVG in React; d3-zoom for zoom and pan; d3-shape's `linkVertical`/`linkHorizontal` for edges. Styles in `ui/web/src/styles.css` (`.g-node`, `.g-group`, `.g-edge.edge-*`).
- **Theme.** The whole UI follows `prefers-color-scheme` only: `:root` holds the light tokens and a `@media (prefers-color-scheme: dark)` block overrides them. There is no way to choose a mode in the UI.
- **Behaviour that has to survive:** hover highlighting of neighbours, selection and the host panel, keyboard focus and menus, `/` search, the minimap, drag to move (pins), palette drag and drop (`drop-ok`/`drop-over` on group and node `rect`s), marks ("unsaved", "edited", "won't deploy"), state dots, run activity pulses and last-deploy colours.

## 2. Design

### 2.1 Light and dark mode, and the map's palette

**The whole UI** gets a theme switch with three choices: **System** (the default, follows `prefers-color-scheme` as today), **Light** and **Dark**. It sits in the header, next to the user menu, and the choice is kept per browser (`localStorage`). It works like this:

- `styles.css` moves its tokens into `:root[data-theme="light"]` and `:root[data-theme="dark"]`. A small script in `index.html` sets `data-theme` before the first paint, so the page doesn't flash the wrong mode. It reads the stored choice, or `matchMedia` for System, and follows changes to the system setting while System is chosen.
- `color-scheme` follows the chosen mode, so form controls and scroll bars match.
- Every existing token (`--bg`, `--surface`, `--text`, `--ok`, `--run`, `--edge-*`, `--group-*` and the rest) gets a value in both modes. Today's two palettes are the starting point. The other pages (forms, tables, run console, dialogs) are checked in both modes, not only the map.
- The run console's output colours and the diff view use the same tokens, so they change with the mode.

**The map** has a palette for each mode (decision 1), scoped to `.network-graph` and switched by the same `data-theme`. The dark one follows the poster. The light one keeps the same design (grid, panels, zone colours, traces), drawn as dark lines on paper:

| Token | Dark | Light | Use |
|---|---|---|---|
| `--map-bg` | `#0b0f15` | `#f6f8fa` | canvas |
| `--map-grid` | `#151c26` | `#e4e8ee` | dot or line grid, a `<pattern>` behind the zoom group that moves with zoom |
| `--map-panel` / `--map-panel2` | `#111821` / `#161f2b` | `#ffffff` / `#f0f3f7` | cards / tiles |
| `--map-chip` | `#19222e` | `#e8edf3` | chips, ports |
| `--map-border` | `#253042` | `#c9d1db` | borders |
| `--map-text` / `--map-muted` / `--map-faint` | `#e6edf3` / `#8d9aab` / `#5d6a7c` | `#1f2328` / `#57606a` / `#8c959f` | text |
| `--map-section` | an orange near `#f0883e` | a darker orange near `#bc4c00` | HARDWARE / SERVICES labels |
| `--map-mono` | `#79c0ff` | `#0969da` | IPs, FQDNs |
| `--map-selection` | `#58a6ff` | `#0969da` | selected outline, focus ring |

The light values are a first pass; M1.2 settles both sets with the contrast script.

Zone colours, one per network kind (decision 3): **upstream** green, **LAN** blue, **DMZ** amber, **VPN** purple (dotted), **management/other** grey. Each has a dark-mode and a light-mode value. In each mode, every zone colour is at least 3:1 against `--map-bg` and every label at least 4.5:1. A small script checks this for both modes. State colours (`--run`, `--stop`, `--missing`) and the edge-kind colours get the same check.

The icons (2.4) must read on both backgrounds. A coloured brand icon goes on a small tile of `--map-chip`, and a one-colour glyph uses `currentColor`.

Fonts: Fira Sans and Fira Code (SIL OFL) as `woff2` files under `ui/web/public/fonts/`, served by the UI itself, never from a CDN (the UI may have no internet access). Only the diagram uses them.

### 2.2 Cards

Every host-like node (host, router, router_ref, upstream_host, gateway) is a card:

```
┌───────────────────────────────────────────┐
│ [icon] gitea · git server          ● VM 102│  header: bold name, muted type, state dot, VM ID right
│        10.0.1.12 · gitea.lab.internal      │  mono, --map-mono
│ SERVICES                                   │  section label (level 3 only)
│ ┌──────────┐ ┌──────────┐                  │
│ │▣ https   │ │▣ ssh     │                  │  tiles: icon, name, sub-line, tag right
│ │ git.…    │ │ tcp 22   │                  │
│ └──────────┘ └──────────┘                  │
│ HARDWARE  2 cores · 4 GB · 40 GB + 100 GB  │
└──[eth0]────────────────────────────────────┘  port(s) on the edge
```

- The left border or header band is the card's zone colour.
- Upstream is a cloud shape with its CIDR and bridge. VPN stays round, CA stays a stadium, both in the same palette.
- Marks ("unsaved", "won't deploy") stay as pills on the corner, restyled.
- Text is measured, not guessed: `measure.ts` uses a canvas `measureText` with the bundled fonts, loaded before the first layout (`document.fonts.load`), and caches widths. `cut()` uses it.

**Detail by zoom** (decision 4). Three levels, switched by a class on the zoom group from d3-zoom's `k`, with hysteresis so it doesn't flicker:

| Level | Zoom | Shows |
|---|---|---|
| 1 | k < 0.6 | header line and state only; cards shrink to that height |
| 2 | 0.6 ≤ k < 1.2 | + IP/FQDN line and the port row |
| 3 | k ≥ 1.2 | + SERVICES and HARDWARE tiles |

Card height depends on the level, so the layout is computed once for each level (cheap: one pass of `layout.ts`) and the current level's boxes are used. Pins keep their x/y at every level. The minimap and Fit use level 2. A setting under the canvas can lock a level ("Detail: auto / compact / full").

### 2.3 Ports and traces

- **Ports.** The router gets one jack per interface (`ens18 WAN`, `ens19 LAN`, `ens20 DMZ`) on its top and bottom edges, each in its zone colour and labelled underneath. Each host gets one jack (`eth0`) on its top edge. Groups get a **bus**: a horizontal line inside the group, under its title, fed by the router's LAN or DMZ port, with a short drop to each host's jack. This replaces the "router → group" edge, which already points at the group in the model.
- **Routing.** `route.ts`, pure and without DOM, like `layout.ts`. Given boxes, ports and edges, it returns orthogonal polylines. Because the layout is tiered, a channel router is enough, with no general maze routing: each edge leaves its port vertically, runs horizontally in a **lane** of the channel between tiers (lanes given out in order of x, so parallel lines don't cross needlessly), then drops to the target. Corners are rounded with radius 8. Edges between hosts in the same group run in the gap above the row. When a pinned node breaks the tier assumption, its edges fall back to a simple three-segment elbow. That's acceptable, and the user can press Re-layout.
- **Styles by kind.** `link`: solid, 3px, zone colour. `flow`: 1.6px, `--edge-flow`, arrowhead. `blocked`: 1.4px dotted red with the cross marker. `uses`: dash-dot purple. VPN: dotted purple. Each line is drawn over a background-coloured stroke 6px wider, so crossings read as gaps.
- **Labels** sit on the longest segment, in 10px muted text on a `--map-bg` pill. Labels that collide are moved along the segment, and dropped at level 1.
- **Many flow edges.** Routes and reach rules can be many. At level 1 and 2, flows between the same pair of nodes are merged into one line labelled "3 routes". The hover highlight and the host panel list them all.

### 2.4 Icons

One `icons.ts` maps host type (and later service name) to an SVG, with a plain glyph per node kind as the fallback. The source is decision 2. The icons are bundled under `ui/web/src/diagram/icons/` and imported, so they're in the build. Nothing is fetched at run time. Each source's licence goes in `ui/web/src/diagram/icons/NOTICE`.

### 2.5 Panels on the canvas

Fixed to the viewport, not the zoom (HTML over the SVG, like the minimap):

- **Title**, top left: the network's name and type.
- **Networks**, top right: each zone's name in its colour, with its CIDR, bridge and gateway (from `groups[].lines` today, from M5's fields later).
- **Legend**, below Networks: one row per edge style, drawn by the same function as real edges, plus the state dot colours. It collapses to a "Legend" button and remembers that per browser.

### 2.6 Structured fields in the model (M5)

Cards need fields, not pre-formatted lines. `network_diagram_model` gains, without removing `lines`:

- on hosts: `vm_id`, `ip`, `fqdn`, `type`, `zone`, `ports` (the service ports `_service_ports` already finds), `services` (the proxy routes, port forwards and DMZ access that target it: name, kind, port, FQDN), `hardware` (cores, memory, disk and data disk, from the host's resolved settings);
- on the router: `interfaces` `[{name, role, ip}]`;
- on groups: `zone`, `cidr`, `bridge`, `gateway`, `dhcp`.

The UI uses a field when it's there and falls back to `lines`, so the UI and model stories can land in either order. The Markdown and Mermaid output don't change (tested).

## 3. Alternatives considered

- **Use homelab-diagram as a dependency or embed its renderer.** No: it's C#/Blazor, its model is physical (switch ports, power, racks), and we want d3.
- **A general orthogonal router (e.g. libavoid or ELK) for edges.** More capable but heavy, and our tiers make a channel router enough. We can look again if free placement becomes the norm.
- **A force layout.** It loses the fixed, readable tiers the current view was built around, and pins already give free placement.
- **Draw the physical layer (Proxmox nodes, storage, switches).** Out of scope. The model is logical. Grouping VMs inside their Proxmox node is a possible follow-up plan, with its own model fields.
- **Canvas instead of SVG.** Not needed at our sizes (tens of nodes), and it would lose CSS styling, `<title>` tooltips and keyboard focus.

## 4. Decisions

All are decided. Decision 1 was decided on 2026-12-21; decisions 2–5 on 2026-12-23, each the recommended option (given first).

1. **Theme.** Decided by the user (2026-12-21): the UI gets light and dark modes, with a System/Light/Dark switch, and the map is designed in both (2.1). Rejected: a map that is always dark.
2. **Icons.** **Decided (2026-12-23):** bundled SVGs from homarr-labs/dashboard-icons for the host types we have (and the services later), with their licence recorded, and a glyph fallback. Rejected: our own one-colour glyphs, which look more uniform, need no third-party licence notes, and lose the colourful look.
3. **Colour means zone.** **Decided (2026-12-23):** colour shows the network zone (upstream, LAN, DMZ, VPN); edge kind is shown by dash and marker. Rejected: colour by edge kind, as today.
4. **Zoom levels.** **Decided (2026-12-23):** three automatic levels, plus a lock under the canvas. Rejected: always full detail, which only reads well zoomed in.
5. **Model fields (M5).** **Decided (2026-12-23):** add structured fields beside `lines`. Rejected: parse `lines` in the UI, which is fragile and ties the UI to strings written for Mermaid.

## 5. Development plan

Features M1–M6, each made of stories. A story is one commit with its checks, and leaves the UI working. Story IDs go in commit messages and the Progress table: "Map M2.3: …". Per the working rule for plans, each story is committed and pushed, and Progress is updated with it.

Every UI story is checked as the earlier UI plans were: `npm run build` and the type check in the `node:22` container, and the headless Chrome harness against all four network files (`home`, `lab`, `workstation-lab`, `examples/test.yaml`) with a fake Proxmox, **in both light and dark mode**. **No story touches Proxmox, OpenBao or any VM.** Nothing runs against `agent-developer` or VMs 301–310.

| Feature | Stories |
|---|---|
| M1 Theme, canvas, fonts and cards | M1.1–M1.8 |
| M2 Ports and traces | M2.1–M2.6 |
| M3 Icons | M3.1–M3.3 |
| M4 Panels | M4.1–M4.3 |
| M5 Structured model fields | M5.1–M5.4 |
| M6 Docs and finish | M6.1–M6.3 |

M1.1 comes first. M1 and M5 can proceed in parallel. M2 needs M1.5, M3 needs M1.4 and M4 needs M1.2.

### M1. Theme, canvas, fonts and cards

| Story | Change | Done when |
|---|---|---|
| M1.1 | Light and dark mode for the whole UI (2.1): tokens under `:root[data-theme=…]`, the pre-paint script in `index.html`, the System/Light/Dark switch in the header, the choice kept per browser, `color-scheme` set to match | Every page reads correctly in each mode; the page doesn't flash on load; System follows a change of the OS setting live; the run console and the diff view switch too |
| M1.2 | The map tokens for both modes, scoped to `.network-graph` (2.1), the grid `<pattern>`, groups and nodes restyled with the current text. A contrast script (`ui/web/scripts/contrast.mjs`) checks the token pairs of both modes, and the build checks run it | Every network renders in both modes; the script passes; drop styling, marks, state dots and run pulses still show |
| M1.3 | Fira Sans / Fira Code `woff2` under `ui/web/public/fonts/`, with `@font-face` and the OFL text | The diagram uses them offline; the rest of the app is unchanged |
| M1.4 | `measure.ts` (canvas `measureText`, cache, `document.fonts.load` before first layout); `cut()` uses it | Long names cut at the right width in both fonts; unit test with a stub context |
| M1.5 | Card component (2.2): header (name · type, state dot, VM ID), mono line, zone band, the upstream cloud. Reads `lines` for now | All node kinds draw as cards in both modes; hover, selection, focus and menus unchanged |
| M1.6 | Zoom levels: `layout.ts` takes a level and gives level-specific heights; the zoom handler sets the level class with hysteresis; minimap and Fit use level 2; the "Detail" lock | Zooming switches detail without jumps; pinned nodes stay put at every level |
| M1.7 | Marks, "won't deploy", last-deploy colours and the drop outlines restyled for both modes | Checked in both modes with a draft open (unsaved and edited marks) and during a stand-in run |
| M1.8 | Switching mode while the map is open: tokens only, no re-layout, and the zoom and selection are kept | Toggling the mode on a zoomed, selected map changes only the colours |

### M2. Ports and traces

| Story | Change | Done when |
|---|---|---|
| M2.1 | Ports in the layout: `layout.ts` returns port positions for the router's interfaces, each host's `eth0` and each group's bus | Unit tests: ports on the right edges for every network shape, home included |
| M2.2 | `route.ts`: the channel router (2.3), lanes, rounded corners, the elbow fallback for pinned nodes | Unit tests with no DOM: no two lanes overlap; every path is orthogonal; pins get a valid fallback |
| M2.3 | Draw buses and traces in place of `link` curves; knock-out under-strokes | Router → bus → hosts reads as one tree on `lab` and `workstation-lab` |
| M2.4 | Flow, blocked, uses and VPN edges through the router, with their styles and markers; flows between the same pair merged at levels 1–2 | `examples/test.yaml` (routes, forwards, reach rules) draws without overlapping lines in a channel |
| M2.5 | Labels on the longest segment, with background pills, collision nudging, hidden at level 1 | No overlapping labels on the four networks at level 2 |
| M2.6 | Hover, highlight, minimap and dragging with traces: re-route while dragging, throttled to one frame | Dragging a host keeps its traces attached; hover highlights its traces |

### M3. Icons

| Story | Change | Done when |
|---|---|---|
| M3.1 | `icons.ts` and the glyph fallbacks for each node kind | Every node has an icon |
| M3.2 | Bundled SVGs for every host type in `networks/schema/` (decision 2), `NOTICE` with the licences | Every type has an icon; a test fails when a schema type has no icon entry |
| M3.3 | Icons for service tiles (https, ssh, postgres, …), used by M5's tiles | Tiles show icons at level 3 |

### M4. Panels

| Story | Change | Done when |
|---|---|---|
| M4.1 | Title panel, top left | Shows the network's name and type; doesn't cover the minimap or the palette |
| M4.2 | Networks panel (2.5) from the groups, using M5.3's fields when they're there | Each zone listed in its colour with its CIDR |
| M4.3 | Legend, drawn with the real edge functions; collapsible, remembered per browser | Every edge style and state colour on the canvas is in it |

### M5. Structured model fields

| Story | Change | Done when |
|---|---|---|
| M5.1 | Host fields: `vm_id`, `ip`, `fqdn`, `type`, `zone`, `ports` | `tests/test_diagram.py` covers them; the Markdown and Mermaid output are byte-identical to before |
| M5.2 | `services` and `hardware` on hosts | Tested for routes, forwards, DMZ access, data disks and defaults |
| M5.3 | Router `interfaces`; group `zone`, `cidr`, `bridge`, `gateway`, `dhcp` | Tested on `home`, an isolated network and one with a DMZ |
| M5.4 | `api.ts` types; cards use the fields when present and fall back to `lines`; SERVICES and HARDWARE tiles at level 3 | Cards show tiles from the live model and from a draft preview |

### M6. Docs and finish

| Story | Change | Done when |
|---|---|---|
| M6.1 | `ui/README.md`: the theme switch, and in the Topology section the detail levels, legend and colours | Written |
| M6.2 | The `d3-network-diagram` and `ui-frontend` skills describe `route.ts`, `measure.ts`, icons, tokens and zoom levels | Written |
| M6.3 | Screenshots of each network at each level in both modes, compared and signed off by the user; move this plan to `completed/` | The user approves the look |

## 6. Risks

- **Routing after drags.** Pins can put a host anywhere, so the channel router's tiers don't always hold. The elbow fallback is plain but always valid, and Re-layout restores the tiers.
- **Density.** The poster we're copying is about 7000px wide, meant to be read closely. Without zoom levels the cards would be unreadable at Fit. M1.6 comes before any tile work for that reason.
- **Contrast and accessibility.** Thin, small text is easy to get wrong in either mode, and a colour that works on black often fails on white. The contrast script (M1.2) checks both modes, focus rings stay visible, and colour is never the only signal (dash patterns and markers carry the edge kind).
- **Icon licences.** Brand icons belong to their projects. They're kept to a bundled, listed set, with the glyph fallback if a licence doesn't fit.
- **Font loading.** Measuring before the fonts load gives wrong widths. The first layout waits on `document.fonts.load`, with a timeout that falls back to system fonts and measures again once they arrive.
