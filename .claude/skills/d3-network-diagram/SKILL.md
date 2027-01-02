---
name: d3-network-diagram
description: How to build the interactive VM network diagrams in the nixlab web UI (ui/web) with d3 - each network's virtual machines drawn from network_diagram_model and Proxmox state as SVG in React 19 (upstream, router, LAN and DMZ groups, hosts, link/flow/blocked/uses edges), with zoom, pan, hover and keyboard use; selecting a VM to see its configuration, settings, reachability, state and runs; and dragging new VMs and services (proxy routes, port forwards, DMZ access) onto the topology as draft network-file changes that are previewed, validated and saved through the editor's path. Use when building or changing the topology view (NetworkGraph.tsx and its pure modules: card, layout, route, traces, labels, measure, icons, panels), its cards, traces, detail levels, panels and legend, its VM panel, palette or drag and drop, or any d3 view of a network's VMs.
---

# Interactive VM network diagrams with d3

These are the diagrams of each network's virtual machines: what's on the network, how it connects upstream, and what traffic the configuration allows. Read the `ui-frontend` skill as well. Its tokens, component classes, loading/empty/error states and role rules apply here too.

## What exists today

- **[src/diagram/NetworkGraph.tsx](../../../ui/web/src/diagram/NetworkGraph.tsx)** draws each network's VMs as a network map ([docs/plans/completed/NETWORK-MAP-LOOK.md](../../../docs/plans/completed/NETWORK-MAP-LOOK.md)) in the **fixed layout** of `layout.ts` (upstream, router, then LAN and DMZ boxes of hosts in a grid; a home network is one box), with `applyPins` moving hosts operators dragged (kept in `<network>.layout.json`, `GET`/`PUT /api/networks/{name}/layout`). It has zoom, pan, Fit, a minimap, hover highlighting, `/` search, the last-deploy overlay, a context menu, drop targets for the palette (`hitRef`), run activity from the console, three levels of detail by zoom with a Detail lock, and panels on the canvas (title, Networks, Legend). React Flow is gone.
- **The pure modules it draws from**, each with Vitest tests beside it (`*.test.ts`, `npm test`), no DOM:
  - `card.ts`: what a node's card shows (`cardOf`: name · type, VM ID, mono addresses, other lines, and at level 3 the FQDN, SERVICES tiles and HARDWARE), from the model's fields with its `lines` as the fallback; `zoneOf`; the levels (`levelFor` with hysteresis, `rowsAt`, `cardHeight`); `fitHeader`; the cloud and zone-band paths.
  - `layout.ts`: `layout(model, level)` boxes, `applyPins`, and `portsOf`, the jacks (router WAN/LAN/DMZ, each host's `ens18`, the upstream bridge, the home gateway) and each group's bus.
  - `route.ts`: a channel router. `route(wires)` turns wires between two ends into orthogonal traces: down, across in a lane of the channel between tiers, down; lanes are given out so wires going the same way don't cross; a pinned end, or ends that don't face each other, fall back to a three-segment elbow. `pathOf` rounds the corners.
  - `traces.ts`: `networkTraces` makes every edge a trace in one routing pass: links (upstream → WAN, router → bus, bus → drop to each jack, round cards in the way), and flows, blocked, uses and the VPN's, with ends in slots clear of the jacks, through the router when they cross it, side to side on one tier, merged by kind and pair below level 3.
  - `labels.ts`: `layoutLabels` places edge labels on their traces' runs, clear of cards, group titles and each other.
  - `measure.ts`: text widths in the map's fonts (`FONTS`, canvas `measureText`, cached), `cut`, and `loadMapFonts`, which the first draw waits for.
  - `icons.ts`: `iconFor` (a host type's bundled logo from `icons/`, else a glyph per node kind) and `serviceIcon` for tiles. `icons/NOTICE` records the logos' source and licence; `icons.test.ts` fails when a type in `networks/schema/` has no entry.
  - `panels.ts`: the Networks panel's rows.
- **The network's own parts** (docs/plans/NETWORK-FEATURES-UI.md): the network itself, the DMZ group and the VPN node are selectable too, as `<network>/network`, `<network>/dmz` and `<network>/vpn` (`parts.ts`: no host ID has a `/`), and open **`NetworkPanel.tsx`**, **`DmzPanel.tsx`** or **`VpnPanel.tsx`** instead of a host's panel. The network is selected from an isolated network's frame (`networkFrame` in `layout.ts`, drawn behind the groups; only its edge and title take clicks, so the map inside it still pans and clears the selection), a home or transit network's group title, or the map title's **Network settings**. They share `PartPanel.tsx` (the frame, **Deploy router**, and `BlockYaml`, a block of the file at a key's path applied with the `yaml` change) and `forms.tsx`'s `BlockFields`. They're not VMs: no state dot, no VM ID, and their deploy is the router's.
- **`HostPanel.tsx`** is the selected host's panel, with tabs: Host settings, Application settings (`AppSettings.tsx`), Dependencies (`Uses.tsx`), YAML (the host's entry as text, applied with the `yaml` change) and History; **`Palette.tsx`**, **`drop.ts`** and **`Workbench.tsx`** add VMs and services by drag and drop or Add…, as draft changes. While there's a draft, the page draws its diagram from `POST /api/networks/{name}/diagram/preview`.
- **`docs/network-diagrams/<network>.md`** draws the same model as Mermaid, written by `playbooks/diagram-network.yaml`.

The d3 modules installed are `d3-zoom`, `d3-selection` and `d3-shape`, with their `@types`. Add others (`d3-force`, `d3-polygon`, `d3-hierarchy`) only when a feature uses them, never the whole `d3` bundle. Check that `npm run build` still passes and that the bundle hasn't grown more than expected.

## The data

Draw what the server already computes. **Don't recompute network meaning in the browser.**

- `api.diagram(name)` returns `Diagram`, which holds:
  - `model`, a `DiagramModel` from `network_diagram_model` in [plugins/filter/network_diagram.py](../../../plugins/filter/network_diagram.py)
  - `hosts` (`HostState[]`, from Proxmox)
  - `deployed_known`, false when Proxmox couldn't be read
- `model.nodes` each have:
  - `id` and `lines` (the label's lines; the first is the title)
  - `kind`: `upstream`, `gateway`, `router`, `host`, `router_ref`, `upstream_host`, `vpn`, `ca` or `empty`, and for a transit gateway (docs/plans/completed/TRANSIT-GATEWAY.md) `transit` (the gateway an isolated network is attached to), `transit_host` (a host across it) and `attachment` (an attached network, on a transit network's own diagram). `upstream_host`, `transit`, `transit_host` and `attachment` open their network rather than the panel.
  - `group`, `shape` (`box`, `circle` or `stadium`), and `pending`
  - for hosts, also `host` (`<network>.<host>`), `name`, `type` and `deployed`, and `deploy_blocked` (why deploying it would stop: a use its router drops) when any
- `model.groups` are the boxes hosts sit in: `net` for a home network, `lan` and `dmz` for an isolated one, `transit` for a transit network (its gateway alone; it draws no bus). A transit network's model also has `route_tables`, which its tables tab reads.
- `model.edges` are `{from, to, kind: link | flow | blocked | uses, lines}`. `uses` edges are hosts' `uses:` entries (dependencies, not firewall rules), drawn dash-dot and hidden with the **Uses** toggle. **`from` and `to` may be a group id, not just a node id.** Resolve both before you build links.
- `Diagram.relations` are the `host_relations` edges of the network's hosts (declared uses, and what the files imply: router, OpenBao, runner, proxy, monitoring), each with `source`, and for uses `opened` and `blocked`. `Diagram.suggestions` are relationships found in settings but not declared. The Dependencies tab is drawn from these, not recomputed in the browser.
- A node's state comes from `stateOf` in `state.ts`: `empty`, `unknown` (Proxmox unread or `deployed` undefined), `missing`, `stopped` or `running`. Use it rather than copying it.
- Nodes and groups also carry the fields their `lines` are written from (`vm_id`, `ip`, `fqdn`, `zone`, `ports`, `services`, `hardware`, the router's `interfaces`; groups' `zone`, `cidr`, `bridge`, `gateway`, `dhcp`). Read the fields, and keep a fallback to `lines` for models without them (`cardOf` does).

If a view needs data the model lacks, add it in `network_diagram.py`, with a test in `tests/test_diagram.py`, and add the field to the types in `api.ts`. The Mermaid Markdown diagrams in `docs/network-diagrams/` use the same model, so keep it backwards compatible.

## How d3 and React share the page

**React renders the SVG, and d3 does the maths.** Use `d3-force`, `d3-hierarchy`, `d3-shape` and `d3-polygon` to work out positions and paths, then render `<g>`, `<rect>`, `<path>` and `<text>` with JSX and the CSS classes.

Use d3 selections only where d3 must own events:
- `d3-zoom` on the `<svg>`, applying the transform to one `<g>` through React state or a ref
- `d3-drag` on node elements

Attach them in `useEffect` on a `ref`, and **remove them in the cleanup** (`selection.on(".zoom", null)`, `simulation.stop()`). React 19 runs effects twice in development, so a missing cleanup shows up as doubled listeners.

**Never use d3 `.html()`, or `dangerouslySetInnerHTML`, with model text.** Labels come from network files. JSX text and d3's `.text()` are safe.

## Layout

The diagram should look the same every time it's opened and after each reload. Calm and stable matters more than lively.

**For one network's VMs, keep the structured layout.** Every isolated network has the same shape, so users learn where to look. `src/diagram/layout.ts` holds it, with its node width, gaps and grid of hosts, computed once for each level of detail:
- upstream at the top, with the router below it
- LAN and DMZ side by side below the router, each a box with its hosts in rows
- the VPN and CA beside the router
- a home network: the gateway, then its hosts and other networks' routers in one box
- a transit network: its upstream, the gateway in its box, then a row of the networks attached to it; an attached network has its transit gateway, and the hosts across it, left of its upstream, cabled to the router's transit jack

Sort hosts in a group by `vm_id` or file order, never by layout. Use a force layout only for views where there is no fixed shape, such as across networks or for trust. The rules below apply to those.

- **Deterministic:** give nodes a starting `x`/`y` from a fixed rule, such as groups in columns or hosts by `vm_id`. Set `simulation.randomSource()` to a seeded generator, so overlapping nodes are nudged apart the same way each time.
- **Settle before drawing:** run the force layout off screen (`simulation.stop()`, then `tick()` about 300 times, or until `alpha() < alphaMin()`) and render the result once. Animate only while the user drags, and then only gently (`alphaTarget(0.1)`, back to 0 on release).
- **Keep positions across reloads:** the page reloads the diagram and polls host state. Keep a `Map<id, {x, y}>` in a ref and copy the stored positions onto the new data before laying it out, so nothing jumps. Only new nodes get new positions.
- **Groups:**
  - pull members together with `forceX` and `forceY` towards each group's centre, plus `forceCollide` sized to the node boxes
  - draw the group behind its members, as either a padded bounding rectangle (like the existing `.topo-group`) or a `d3-polygon` hull
  - keep the DMZ visibly separate from the LAN
- **Fixed parts stay fixed:** the upstream and router nodes get `fx` and `fy`, so the network's spine doesn't move.
- **Trees** (a CA and what it signs, or home and its networks) use `d3-hierarchy` `tree()` or `cluster()`, not a force layout.
- Node size: reuse `NODE_W` (230px) and `LINE_H` (17px); a card's height is `cardHeight(cardOf(node), level)`, so the layout and the drawing agree. Measure text with `measure.ts` in the font it's drawn in, after `loadMapFonts`; don't guess widths from character counts.

## Look

Style everything through CSS classes in `styles.css`, under `/* Topology (diagram/NetworkGraph.tsx) */`, using the tokens. Don't set colours in attributes or in JS: a mode switch must restyle the map without a render (the map's header comment says so).

- **Tokens.** `.network-graph` holds the map's palette for each mode: `--map-bg`, `--map-grid`, `--map-panel`/`--map-panel2`, `--map-chip`, `--map-border`, `--map-text`/`--map-muted`/`--map-faint`, `--map-section`, `--map-mono`, `--map-selection`, the outcome colours `--map-ok`, `--map-warn`, `--map-bad` (with `-bg`) and `--map-new-bg`, the zone colours `--zone-upstream`, `--zone-lan`, `--zone-dmz`, `--zone-vpn`, `--zone-other`, and `--run`/`--stop`/`--missing`/`--edge-*` tuned for the canvas. Inside the map the general tokens (`--surface`, `--border`, `--text`, `--accent`, `--ok`…) point at these, so buttons and panels over the canvas follow. A new token needs a value in both `.network-graph` blocks and a pair in `ui/web/scripts/contrast.mjs`, which `npm run build` runs.
- **Colour means zone** (a class `zone-*` sets `--zone`): groups' borders and titles, a card's band, icon and jacks, and link traces. Edge kind reads from line and marker, never colour alone.

| Element | Style |
|---|---|
| Card | `.g-body` (the `rect`, or the cloud's `path`): `--surface` fill, `--border` stroke; `.g-band` on the left in `--zone`; icon on a `--map-chip` tile; name · type, then the state dot and VM ID on the right; addresses `.g-mono` in `--map-mono` |
| State | a dot: filled `--run` (running), a `--stop` square (stopped), a dashed `--missing` ring (not deployed); not deployed also dashes the card |
| `link` | `.g-trace.kind-link`: solid 3px in `--zone`, over `.g-trace-under`, a wider stroke of `--map-bg` so crossings read as gaps |
| `flow` | 1.6px `--edge-flow`, arrow marker |
| `blocked` | dotted `--edge-blocked`, cross marker |
| `uses` | dash-dot `--edge-uses`, open arrow |
| VPN | dotted `--zone-vpn` |
| Groups | border and title in `--zone`, a 6% wash; titles drawn above the traces with a halo of `--map-bg` |
| Edge labels | 11px on a `--map-bg` pill, placed by `labels.ts`; none at level 1 |
| Marks | small uppercase pills on the card's corner (`.g-mark`) |

- Selectors that style a node's shape use `.g-body`, not `rect`, so they apply to the cloud too.
- Make SVG `id`s unique per diagram with `useId()`, for markers, patterns and gradients. Two diagrams on one page must not share marker ids. The legend's lines reuse the diagram's markers.
- The legend is on the canvas (`MapLegend`): every line style present, drawn with the real classes and markers, the state dots and the marks in use. Add a row when you add a style.
- Put the SVG in the bordered `.graph` box with a fixed height.

## Interaction

- **Zoom and pan:** `d3-zoom`, with `scaleExtent([0.25, 3])`. Fit everything on first draw. Offer "Fit" and "+/−" buttons, because not everyone has a scroll wheel or trackpad. Don't zoom from the scroll wheel unless the pointer is over the diagram.
- **Hover:** highlight the node, its edges and its neighbours, and dim the rest to about 0.25 opacity. Show the full `lines` in a `title` element or a small tooltip. Keep tooltips inside the box.
- **Select:** a click on a VM calls `onSelect(hostId)`, as `Topology` does. The configuration panel (below) follows. The host table is on the page's **Hosts and connections** tab; clicking a row there opens the same panel (`HostPanel` with `inline`) under the row, as an accordion. It is apart from the topology's selection: only clicking a node opens the panel beside the diagram. A click on empty space, or Esc, clears it. Selection shows as `stroke: var(--accent)` at 3px. The VM's row in the host table gets `tr.selected` too.
- **Drag:** two kinds, each covered in its own section below:
  - adding a VM or service from the palette
  - moving a VM between LAN and DMZ

  Dragging doesn't rearrange the fixed layout. Each VM has its place in its group's grid.
- **Live state:** when host state changes on a poll, change only classes. Don't re-run the layout.

## Selecting a VM: its configuration

Selecting a VM opens a panel beside the diagram, or below it when the page is narrow. The panel shows that VM's configuration, gathered from what the page already loads:

| Part | From |
|---|---|
| Name, type, VM ID, address, zone, `core` | the host entry in the network file (`api.network(name)` → `data.hosts`, matched by `name`) |
| State: running, stopped, not deployed, unknown, and how old the reading is | `HostState` and `ProxmoxState.age` from `api.diagram` |
| Settings | the entry's `settings:`, merged over the defaults in its type's schema (`api.schema()` → `settings[type].properties`). Mark the values set in the file apart from defaults. Show each property's `description` as its hint. |
| Disk, CPU, memory | `data_disk`, `cpu`, `cores`, `memory_mb` from the entry |
| Reachability | `expose:` (port forwards), `proxy:` (its web routes and whether each is `external`), `reach:` for DMZ hosts, and the `flow` and `blocked` edges touching it, with their labels |
| Dependencies | what it uses and what uses it (`Diagram.relations`), whether each use is opened, and the suggestions (`Diagram.suggestions`) with Declare and Ignore |
| Secrets | **where** they're kept only: `secrets/<network>/<host>.env` or the network's OpenBao at `<network>/<host>`. **Never the values.** The panel doesn't fetch them, and no endpoint should return them. |
| Recent runs | runs whose `host` is this VM, or whose network is its network, linking to `#/runs/<id>` |

Other node kinds have panels too:
- **The router** shows the network's settings: `cidr`, `gateway`, `dmz`, `dhcp` and the `security:` block.
- **A `router_ref`** links to its network's page.
- **The upstream or gateway** shows the upstream network.

Actions in the panel:
- **The YAML tab** edits the host's entry as text (`hosts_yaml` from the server, applied with the `yaml` change), and links to the whole file in the editor.
- **"Deploy host"** (operators), beside the host's name, starts the same run as the page's button. It's disabled while `deploy_blocked` says the deploy would stop.
- **"Destroy host"** (admins) uses the existing guarded flow: the Allow destroy switch, the typed name and a TOTP code.

The panel only shows these actions. It adds no new way to do them.

The panel is read-only unless the user's role is operator or higher. Editing in the panel is allowed for simple fields, such as settings from the schema, and uses the same change and preview path as dropping (below). A host's `proxy:`, `expose:` and `reach:` entries are lists in Host settings (`Entries.tsx`, shared with the editor's Form tab), edited with `set`/`delete` at each entry's path; removing the last entry deletes the key. Leave anything more complex to the YAML tab.

## Adding VMs and services by drag and drop

Operators can build up a network by dragging items onto the diagram. **The diagram edits the network file. It never deploys.** A drop makes a draft change to the file. The user reviews and saves it, then deploys it separately with the usual buttons. Hide the palette and drop targets from viewers (`useCan("operator")`). The server checks the role on preview and save anyway.

### The palette

The palette is a list beside the diagram. Each item shows the type's name and the first sentence of its schema `description`:
- **Network** (isolated networks only): **DMZ** sets `network.dmz`, and **VPN** the router's `settings.vpn`. Each drops on the router node alone, and is refused when the network has one already. Their dialogs fill in the server's suggestions (`api.suggestDmz`, `api.suggestVpn`).
- **VMs:** one item per host type in `schemas.host_types`, except `router`, which comes with the network.
- **Services on a VM:**
  - **"Web route"** adds a `proxy:` entry. It needs a `proxy` host on the network.
  - **"Port forward"** adds an `expose:` entry. It's for isolated networks only.
  - **"DMZ access"** adds a `reach:` entry. It's for a DMZ host only.
  - **"Upstream access"** adds a `reach:` entry naming `<upstream>.<host>`. It's for hosts of an isolated network.
  - **"Transit access"** adds a `reach:` and a `uses:` entry naming a host on another network attached to the same transit gateway. It's offered only on an attached network. The palette isn't shown on a transit network, whose only host is its gateway.
  - **"Dependency"** adds a `uses:` entry, through the same dialog as the panel's Add use…, and offers the `reach:` its router needs.

### Drop targets

Each item has only certain valid targets:

| Item | Valid target | The change |
|---|---|---|
| A host type | the LAN group, or the home network's group | `append` to `["hosts"]`, without `zone` |
| A host type | the DMZ group | the same, with `zone: dmz` |
| Web route | a host on a network with a `proxy` host | `append` to `["hosts", i, "proxy"]` |
| Port forward | a host on an isolated network | `append` to `["hosts", i, "expose"]` |
| DMZ access | a DMZ host; then pick the LAN host | `append` to `["hosts", i, "reach"]` |
| Dependency | the host that uses another; then pick that host | `append` to `["hosts", i, "uses"]`, and to `reach` when ticked |
| An existing VM | the other zone's group | `set` `zone` and `ip` (see below) |

While dragging, outline the valid targets in `--accent` and dim the rest. Over an invalid target, show the reason as text near the pointer. For example: "This network has no DMZ", "Add a proxy host first", or "A network can have only one openbao host". These hints only help the user. **The server's validation decides.** Don't write a second validator in the browser.

### The drop dialog

Every drop opens a small form (`dialog.confirm` style) before anything changes:
- **New VM:**
  - name: default `<type>-new` (with `_` replaced by `-`), made unique on the network
  - VM ID: default `schemas.next_vm_id`
  - address: leave it blank for the user, and say which subnet it must be in
  - `data_disk.size_gb`, for the types that need one
  - the required settings from its schema
- **Service:** its fields, such as a route's `name` and `port`, or `external`.
- **Moving a VM between LAN and DMZ:** the new address. Explain that the next network deploy moves it, router first ([networks/README.md](../../../networks/README.md#dmz)).

Submitting sends the changes to `api.preview(network, { text, changes })`, as `Editor.tsx`'s `change()` does. Use the `Change` ops (`set`, `delete`, `append`) and their paths. Don't build YAML in the browser. The server keeps comments and layout.

### The draft

- **Draw the draft on the diagram:** new VMs are dashed, marked "unsaved", in their group. Changed VMs get an "edited" badge, and hosts with a problem in the draft a "problem" one, which wins over the others. Each mark has a tooltip (`markTitles`): how many changes and which, or the problems.
  - The draft's diagram comes from `POST /api/networks/{name}/diagram/preview`, which draws a draft with problems too (`Networks.draft_diagram`), with `problems` by host ID and `left_out`, the hosts it had to leave off. List those above the map as links to their panels; a host's panel works without its card. Fall back to the saved diagram only on a 409, and say so.
  - Keep the text and hash from the last preview, as the editor does. Later drops build on that preview's text.
- **Show the outcome under the diagram:**
  - the preview's `errors` and `warnings`, using `.messages`
  - the `diff`, using `pre.diff`
  - Save and Discard buttons
- **Save** calls `api.save(network, baseHash, text)`. Show its refusals as they come:
  - errors in the file
  - the file changed on disk since it was opened
  - a run is using the network

  Saving commits the file when the network folder is a repository, so report that commit, as the editor does.
- After a save, offer "Deploy host" for the new VM as a separate action. Never deploy automatically.
- Removing a VM is not a drag action. Removing it from the file is an editor job. Destroying its VM is the guarded destroy flow.
- **A new VM must name the hosts it needs**: the schemas' `required_refs` (from `required_host_refs()` in network_config.py: cluster members' `cluster`, and `x-required` settings) give them; `refFields` in `drop.ts` offers the draft's hosts of those types, the add dialog asks for them, and `targetsFor` dims every place when there's none to name. After **Add to the draft**, select the new VM (`addedHost`).

### Drag and drop mechanics

- Use **pointer events** (window `pointermove`/`pointerup` listeners, as `Workbench.tsx` and `NetworkGraph.tsx` do), both from the palette and on the diagram, not HTML5 drag and drop, which can't hit-test SVG groups well and doesn't work with touch. d3-zoom's `filter` leaves presses on hosts to the host drag.
- Turn the pointer position into diagram coordinates with the zoom transform's `invert`. Then find the target in the layout's boxes (`layout.ts`), not with `elementFromPoint`.
- Drag a ghost of the item with `pointer-events: none`. Pressing Esc cancels the drag.
- **Every drag needs a keyboard and button route too.** Give each palette item an "Add…" button that opens the same dialog, with a target picker (group or host). Give the panel a "Move to DMZ/LAN" button. Drag and drop must never be the only way.

## Accessibility

- Give the `<svg>` `role="group"` and an `aria-label` such as "Topology of lab". Give each node `<g>` `tabIndex={0}`, `role="button"` and an `aria-label` from its lines and state ("web, 10.10.0.20, running"). Enter or Space selects it.
- Arrow keys pan and `+`/`-` zoom when the diagram has focus. Keep a visible focus ring (`stroke: var(--accent)`).
- Respect `prefers-reduced-motion`: no animated transitions, and no movement after drag release.
- A diagram never replaces the table. Every fact in it must also be in the host table or the page's text.

## Performance

These are small graphs, usually tens of nodes and at most a few hundred across every network. Render with React and SVG, with no canvas. Avoid `setState` on every simulation tick, which is why the layout settles first. While dragging, update positions through a ref and `requestAnimationFrame`, and commit to state on release.

## Where things go

- `src/diagram/` holds d3 code. `layout.ts` has pure functions (model and previous positions in, positions out) with no DOM, so they can be tested later. `NetworkGraph.tsx` holds the component, and `state.ts` the shared `stateOf`.
- Page files pass `model`, `hosts`, `known`, `selected` and `onSelect`, the same props as `Topology`. That way a page can switch between the two views. Editing adds optional props: the network file, the schemas, and `onChange(changes)`. Without them, the diagram is read-only.
- More files in `src/diagram/`:
  - `VmPanel.tsx`: the configuration panel
  - `Palette.tsx`: the palette
  - `drop.ts`: pure functions mapping a drop to a target and its `Change[]`
  - `useDraft.ts`: the preview, its hash, Save and Discard, sharing code with `Editor.tsx` rather than copying it. Move the editor's preview and save logic into a hook both use.

## Checking your work

1. `cd ui/web && npm run typecheck && npm test && npm run build`
2. If the model changed: `.venv/bin/python -m unittest tests.test_diagram`, then the full suite.
3. In the dev server (`./ui.sh`, then `npm run dev` in `ui/web`), check:
   - a home network, an isolated network with a DMZ, an empty network, and one with undeployed hosts
   - Proxmox unreachable (`deployed_known: false`)
   - light and dark mode, and about 400px wide
   - keyboard only (Tab to a node, Enter to select)
   - a reload: nodes must not move
   - selecting each node kind, and confirming the panel shows defaults apart from values set in the file, and never a secret value
   - dropping each palette item on a valid target and an invalid one
   - the dialog, draft, diff and Save, and that the saved file keeps its comments
   - the refusals: a stale file, a run in progress, a draft with errors
   - as a viewer: no palette, no drop targets, panel read-only
   - the keyboard route for adding and moving a VM

   Use a throwaway network file, such as a copy of `networks/examples/test.yaml`. **Don't deploy from these tests** unless the user says to.
4. Server tests if any endpoint changed (`tests/test_ui_editor.py` and `tests/test_ui_server.py`): `.venv/bin/python -m unittest discover -s tests`.
   - two diagrams on one page: markers stay correct
5. Pure modules in `src/diagram/` (`measure.ts` now, `layout.ts` and `route.ts` next) have Vitest tests beside them (`*.test.ts`), run with `npm test`. They run in Node, without a DOM: pass stubs (a `TextContext`, a `FontFaceSet`) rather than reaching for jsdom.
