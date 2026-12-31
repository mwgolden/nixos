# Plan: the DMZ and the VPN in the web UI

Two parts of an isolated network can only be written as YAML today:

- the **DMZ**, the network's `dmz:` block. The editor's Form tab says "DHCP, the DMZ, VPN and security are edited in the YAML tab" ([Editor.tsx](../../ui/web/src/Editor.tsx)), and the new-network form has no DMZ either;
- the **VPN**, the router's `settings.vpn`. Its schema is in [router.json](../../networks/schema/router.json), but the settings form has no control for a setting with nested fields, so the router's panel lists it as "Set in the YAML tab" ([forms.tsx](../../ui/web/src/forms.tsx)).

Everything after that already works in the UI. Once a `dmz:` block exists, the diagram draws the DMZ group, hosts can be dropped into it, **Move to network…** offers `zone: dmz`, and the palette's DMZ access finds its DMZ hosts. Once `settings.vpn` exists, the diagram draws a VPN node beside the router, and the router's deploy makes the keys and the client files.

This plan adds both to the UI the way hosts are added and configured:

- a **Network** section in the palette, with **DMZ** and **VPN** items, each dropped on the router (or Add…), which opens a dialog with suggested values;
- the DMZ group and the VPN node on the diagram are **selectable**, and each opens a panel like a host's: Settings (a form from a schema), what's in it (hosts, or peers), YAML, and its actions;
- the same forms in the editor's Form tab, and the DMZ in the new-network form;
- for the VPN, a way to get a peer's client file to its device (section 4).

Like every palette change, it edits the draft of the network file. Nothing is deployed until the user saves and deploys.

## Progress

Done 2026-12-31: every story below. Started 2026-12-31. The user approved the live stories (N0.1, N6.2) on throwaway test networks. The live test held commits back (its network file breaks one example test while it's in `networks/`), so phases 1 to 5 were built during it and committed after its cleanup, one commit per phase (phases 3 and 4 in one, as the VPN panel holds both).

N0.1, live on the test network (2026-12-31): test-router, test-web on the LAN, then test-proxy, from a copy of `networks/examples/test.yaml` without its `dmz:` block. Checked:
  - A `dmz:` block added to the running network, the router deployed alone: it made vmbr6, hotplugged net2, and `ens20` took its address without a reboot; DNS answered on the DMZ address.
  - test-proxy added in the DMZ with an external route to test-web, `deploy-network`: the route answered 200 through the router's 443.
  - `dmz.bridge` moved to vmbr7, `deploy-network`: the router's card moved, and the proxy's deploy looked for it on its old bridge (a 60-second timeout, ignored), moved its card to vmbr7 and found it. The route still answered; vmbr6 stayed on Proxmox.
  - The DMZ removed and the proxy moved to the LAN in one change, `deploy-network`: **failed**. The router went first and dropped its DMZ address, so the proxy's deploy could reach it neither at its old address nor at its new one (its card was moved, its system wasn't). Recovered by putting the DMZ back, and then, as in the replay below, done in order.
  - Replayed in order: with the DMZ removed from the file but test-proxy still on vmbr7, the router's deploy refused before changing anything, naming test-proxy; with the DMZ back, test-proxy's deploy moved it to the LAN; then without the DMZ, the router's deploy passed its check and took net2 off. `verify-network` passed.
  - `settings.vpn` added with two peers: laptop (the deploy made its key) and phone (its own `public_key`, made apart): `wg show` listed both, and the folder held laptop's key pair and both client files. Connecting with laptop's file from a container here didn't run: the container couldn't make a kernel WireGuard interface, so this step proved nothing about a connection; that's left to N6.2.
  - laptop removed: `wg0` dropped it, and its `.key`, `.pub` and `.conf` were deleted (N1.5). Added again under the same name, it got a new key.
  - `endpoint: vpn-test.example`: both client files said `Endpoint = vpn-test.example:51820`, laptop's file changed, and the router's key didn't.
  - `settings.vpn` removed: `wg0` was gone and nothing listened on 51820; the folder was kept, the router's key included (decision 7). `verify-network` passed.
  - The network was destroyed, the bridges made for it (vmbr6, vmbr7) removed and vmbr2, there before, kept; its file deleted, and `secrets/test/` put back as it was before the test.

  Fixed while doing it:
  - A removed DMZ's card stayed on the router: `nics_absent` only named the transit card (net3). It names net2 too now, when the network has no DMZ.
  - The router's deploy refuses to take its DMZ away while a VM still has a card on the DMZ's bridge (`router_dmz_stranded`), and says to deploy those hosts first. The DMZ panel, the editor and `networks/README.md` give the order: move the hosts, save, deploy them, then remove the DMZ and deploy the router.
  - With the DMZ added back to a running router, dnsmasq listened on `ens20`'s link-local address but not on 10.9.1.1: it had restarted with the switch, before the deploy put the address on, and `bind-dynamic` missed it (in the first add it hadn't). The deploy restarts dnsmasq when it puts an address on.
  - Not this plan's: two skipped transit tasks rendered their names from a missing bridge (`Look up << error 1 … >>`); they're named plainly now.

N6.2, live from the web UI (2026-12-31): the UI server from this branch on 127.0.0.1, with a throwaway admin account, driven in headless Chrome over its DevTools protocol (clicks and typing in the page, as a person would). Checked:
  - **New network…** made `test` (isolated, vmbr2, 10.4.0.0/24, router VM 901 at 192.168.1.90) with its router and no DMZ. The palette's Network section had **DMZ** and **VPN**.
  - **Add DMZ…** suggested vmbr6 and 10.4.1.0/24, the /24 after the LAN's; the DMZ group appeared on the draft's diagram. A webserver was added to the LAN and a proxy to the DMZ from the palette, a web route made external, and **Add VPN…** suggested 10.204.0.0/24 and port 51820, with a first device, phone, whose key was made apart and only its public key pasted. **Review and save…** wrote the file as asked.
  - **Deploy network** from the page: the first run stopped at test-web's first switch (`logrotate-checkconf` couldn't read `/var/log/nginx`, not this plan's; the same role deployed cleanly in N0.1); the second deployed all four hosts, and the external route answered 200.
  - Selecting the VPN node opened its panel. **Add peer…** added laptop with a key the deploy makes; saved, the panel's **Deploy router** ran `deploy-host` for the router.
  - **Client file…** gave phone's file (its placeholder, not logged) and laptop's (its private key; logged in `ui-state/secrets.log` as `show VPN client file`, without the file). No code was asked, as the login's code counts for the session by default (`LOGIN_STEPS_UP`), and no QR code was drawn, as `qrencode` isn't installed here: the dialog said both. With each file (phone's with its own private key put in), a container here (userspace WireGuard; the file's `DNS =` line left out, which the container can't apply) got a handshake, pinged test-web and fetched its page over the VPN: 200.
  - **Remove** on laptop, saved, **Deploy router**: `wg0` listed only phone, and laptop's three files were deleted.
  - **Remove VPN…**, and the proxy moved to the LAN in its panel's settings, saved, **Deploy network**: `wg0` was gone, and the proxy's deploy found it in the DMZ and moved it. Selecting the DMZ group's title opened its panel, its **Remove DMZ…** enabled with no host left in it; saved, the router's **Deploy host** passed the check of N0.1 and took net2 off. **Verify** passed.
  - The network was destroyed, vmbr6 removed and vmbr2 kept, its file deleted, `secrets/test/` put back as it was, and the throwaway account, server, browser and the copies of the client files deleted.

  Fixed while doing it:
  - **Remove VPN…** left `settings: {}` on a router whose only setting was the VPN; it deletes `settings:` then.

Settled while building:
  - **Decision 1**: the selections are `<network>/dmz` and `<network>/vpn`; `parts.ts` has `partOf` and `isHostSelection`, and the workbench opens the DMZ's, the VPN's or a host's panel from it.
  - **Decision 5**: the deploy's token can list the node's bridges (`GET /nodes/{node}/network` answered during N0.1), but suggestions still avoid only the files' bridges, as `suggest_new` does: a bridge a file doesn't name may still be one someone made by hand.
  - **The VPN's form**: the router schema's `vpn` was already one the settings form can draw (its peers are a list of mappings of strings), so the router's card in the editor edits it as it is (N5.1). The router's panel leaves it out and points to the VPN's panel (N3.4).
  - **YAML of a block** (N1.3): the `yaml` change also takes a key's path, such as `["network", "dmz"]`, two keys deep at least, and `editor.blocks_yaml` cuts the DMZ's and the router's VPN's blocks out for the panels. Deleting a block ruamel had given the comment lines after it now gives them to the key before it.
  - **QR codes** (N4.2): the server's `totp.qr` (qrencode) makes them, now with the text on its standard input, never its command line; the response has `qr_svg`, made then and kept nowhere, and the dialog shows it as an image. No QR library in the browser.
  - **`suggest_new`** also avoids VPN subnets now, and suggests a DMZ (N5.2).

- [x] Phase 0: check adding, changing and removing a DMZ and a VPN on a running network
  - [x] N0.1: the DMZ and VPN cases on a throwaway network ([phase 0](#phase-0-the-running-network-cases), steps 1–9)
- [x] Phase 1: the server side (schemas, suggestions, model fields, peer key cleanup)
  - [x] N1.1: `networks/schema/network/dmz.json` and the `vpn` descriptions in `router.json`, served by `api.schema()`, with tests that keep them equal to the validator's keys
  - [x] N1.2: `suggest_dmz` and `suggest_vpn`, and their endpoints
  - [x] N1.3: the editor's `set` and `delete` of `network.dmz` and the router's `settings.vpn`, keeping comments
  - [x] N1.4: the diagram model's new fields (the DMZ group's hosts and rules, the VPN node's settings and peers, the router's `dmz` and `vpn`)
  - [x] N1.5: the router's deploy deletes the key files of peers no longer listed (decision 7)
- [x] Phase 2: the Network palette items and their dialogs
  - [x] N2.1: the Network section and the DMZ item, its targets, changes and dialog
  - [x] N2.2: the VPN item, its targets, changes and dialog
- [x] Phase 3: the DMZ and VPN panels
  - [x] N3.1: selecting the DMZ group and the VPN node (`<network>/dmz`, `<network>/vpn`), by pointer and keyboard
  - [x] N3.2: the DMZ panel
  - [x] N3.3: the VPN panel, with its peers
  - [x] N3.4: the router panel's DMZ and VPN lines
- [x] Phase 4: client files for VPN peers
  - [x] N4.1: the client file endpoint, guarded for generated keys
  - [x] N4.2: Client file… in the VPN panel: text, download and QR code
- [x] Phase 5: the editor's Form tab and the new-network form
  - [x] N5.1: the `dmz` and `vpn` sections in the editor's Form tab
  - [x] N5.2: "With a DMZ" in the new-network form
- [x] Phase 6: docs and a live check
  - [x] N6.1: the docs and skills
  - [x] N6.2: the live check from the UI ([phase 6](#phase-6-docs-and-a-live-check))

## 1. Why "like a host", and where they aren't one

Configuring the DMZ and the VPN like hosts fits. Each is one entry in the file with a few settings, each has a place on the diagram, and users already know the palette → dialog → panel → review → deploy path. But neither is a VM, and their panels must not pretend to be:

| A host has | The DMZ and VPN instead |
|---|---|
| a VM ID, a state dot, Proxmox state | none. The DMZ's state is whether the router has its card (`ens20`) and the bridge exists; the VPN's, whether `wg0` is up with the listed peers. The panels show the router's state and these facts, not a dot of their own |
| **Deploy host** | **Deploy router**. For the DMZ, the router's deploy makes the bridge if it's missing (`roles/router/tasks/prepare.yml`), adds its card (`proxmox_vm`'s *Add network cards*, hotplugged) and its rules. For the VPN, it makes the keys, installs the router's, checks `wg0` and writes the client files. DMZ hosts are deployed on their own afterwards |
| **Destroy host** (guarded, TOTP) | **Remove DMZ** and **Remove VPN**: file changes. Remove DMZ is refused while any host has `zone: dmz` (validation already refuses `zone: dmz` without a `dmz:` block). The next router deploy takes the DMZ card off (*Remove network cards it no longer has*) or `wg0` down. The DMZ's bridge stays (decision 4); the VPN's keys are decision 7 |
| many per network | at most one of each, and only on an isolated network (not home, not transit) |
| settings that are its own | settings other things depend on. Changing the DMZ's `cidr` or `gateway` re-addresses every DMZ host, and changing its `bridge` moves each DMZ host's card. Changing the VPN's `endpoint` or `port`, or the router's key, means every client file has to be handed out again. The panels say what a change implies (section 5) |

So: palette items and panels, yes. Host types, no. Neither is added to `HOST_TYPES` or `networks/schema/<type>.json`, where the palette, the icon test (`icons.test.ts` reads `networks/schema/*.json`) and `tests/test_host_types.py` would take them for VM types. The VPN stays in the router's `settings.vpn`; only the UI gives it a node and a panel of its own.

## 2. What exists

| Piece | Today | Use |
|---|---|---|
| DMZ validation | `check_dmz` in [network_config.py](../../plugins/filter/network_config.py): `DMZ_KEYS = {bridge, cidr, gateway, dhcp, reserved}`, the bridge and subnet unique across networks, the gateway in the subnet, DHCP checked like the LAN's | Unchanged. It's the only judge; the UI's hints only help |
| VPN validation | `check_vpn`: `VPN_KEYS = {cidr, port, endpoint, peers}`, the subnet unique across networks, the port free on the router's WAN address, peers' names (labels, unique, not the router's) and addresses (in the subnet, not the router's `.1`, unique) | Unchanged |
| VPN schema | `vpn` in `networks/schema/router.json`, with its properties and `peers` items | The VPN panel's form reads it. Its properties get descriptions (phase 1) |
| Diagram model | the `dmz` group with `zone`, `cidr`, `bridge`, `gateway`, `dhcp`, and a `dmz_empty` node when it has no hosts; a `vpn` node (`kind: vpn`) whose lines are the subnet and peer names, and a flow to the router labelled with the endpoint | The panels read these, with the fields phase 1 adds. The palette's drop target is the router node |
| Draft preview | `POST /api/networks/{name}/diagram/preview` draws the draft | A new DMZ or VPN shows as soon as its dialog is submitted, so the user can drop a proxy into the DMZ at once |
| Suggestions | `suggest_new` in [ui/server/networks.py](../../ui/server/networks.py) picks a bridge and a subnet no file uses, for new networks | Reused for the DMZ's bridge and subnet, and the VPN's subnet |
| Drop targets | `targetsFor` in [drop.ts](../../ui/web/src/diagram/drop.ts), `changesFor` turning a drop into `Change[]` | New `{kind: "dmz"}` and `{kind: "vpn"}` items |
| Selection | `onSelect(hostId)`: only hosts open a panel | Extended to the DMZ group and the VPN node |
| Guarded secrets | the Admin page's Secrets tab: **Show…** for admins, with a fresh authenticator code good for five minutes, logged in `ui-state/secrets.log` with key names and never values ([ui/README.md](../../ui/README.md)) | The guard for showing a client file (section 4) |
| VPN keys | `roles/router/tasks/vpn-keys.yml`: the router's and each peer's key pair in `secrets/<network>/vpn/` on the machine that runs the deploy, kept across redeploys; `<peer>.conf` client files with the private key in them | Unchanged, except that a removed peer's files are deleted (decision 7) |
| Router deploy | DMZ: bridge, card, rules, DNS on the DMZ address, checks of each rule. VPN: keys, `wg0`, the check of its key, port and peers | Unchanged. Adding, changing and removing either on a **running** network hasn't been tried live from the UI's point of view: phase 0 |

## 3. Design

### The palette items

A new **Network** section at the top of the palette, shown only on isolated networks (as Upstream access is only shown with an upstream):

- **DMZ**: "A second bridge behind the router, for hosts reached from outside."
- **VPN**: "WireGuard into this network, for your own devices."

| Item | Target | Valid when | Otherwise |
|---|---|---|---|
| DMZ | the router node | the network has no `dmz:` | "This network has a DMZ already" (and the DMZ group is outlined so it can be found) |
| VPN | the router node | the router has no `settings.vpn` | "This network has a VPN already" (and the VPN node is outlined) |

Add… opens the same dialog without a drop, since there's only one place each can go.

### The DMZ dialog

| Field | Default | Note |
|---|---|---|
| bridge | the next `vmbr<N>` no network file uses (`suggest_dmz`, below) | "Created by the router's deploy if missing." |
| cidr | a /24 next to the LAN's: `10.N.1.0/24` when the LAN is `10.N.0.0/24` and it's free, else the next free /24 | as lab and the test example do |
| gateway | the subnet's first address | "The router's DMZ address, also the DMZ's DNS server." |
| DHCP | off | a toggle that opens start, end and lease time, defaulting to .100–.199 and 12h |
| reserved | empty | advanced |

It submits one change: `{op: "set", path: ["network", "dmz"], value: {...}}`. The server writes it into the file's `network:` block, keeping comments, as the editor's changes do.

Under the fields, what happens next: save, then deploy the router; then move or add hosts in the DMZ (a proxy first, with external routes); validation will start warning about published hosts still on the LAN.

### The VPN dialog

| Field | Default | Note |
|---|---|---|
| cidr | a free /24 under 10.200.0.0/16, `10.(200+N).0.0/24` for the network's `10.N` (as workstation-lab's `10.201.0.0/24`), else the next free one (`suggest_vpn`) | "The VPN's own subnet; the router is .1." |
| port | 51820, or the next UDP port free on the router's WAN address | "UDP, on the router's WAN address." Validation checks it against the router's forwards |
| endpoint | empty, meaning the router's `wan_ip` (shown as the placeholder) | "What clients connect to: a name or address the devices can reach." |
| first peer | a name and the subnet's `.2` | optional; peers can be added in the panel |

It submits `{op: "set", path: ["hosts", <router>, "settings", "vpn"], value: {...}}`, leaving out `port` and `endpoint` when they're the defaults.

Under the fields: save, then deploy the router; the deploy makes each peer's client file; then get it to the device (section 4). If the devices are outside the home LAN, the home router must forward the UDP port to this router's WAN address, which the project doesn't manage.

### The DMZ panel

A click on the DMZ group's title or empty space selects it (the group, not the hosts in it), and Enter does the same when the group has focus. The selection id is `<network>/dmz`. Host IDs are `<network>.<host>`, and a host may be named `dmz`, so a dotted id could clash; a `/` can't appear in either name (decision 1).

Tabs, as a host's panel has:

- **Settings**: the form from `networks/schema/network/dmz.json`, each field's description as its hint, values set in the file marked apart from defaults. Editing goes through the same change and preview path as the host panel's settings. Read-only for viewers.
- **Hosts**: the hosts with `zone: dmz`, each linking to its panel, and the DMZ → LAN rules (`dmz_rules`: the proxy's backends and `reach:` entries), as the router's verify prints them.
- **YAML**: the `dmz:` block as text, applied as a `set` of `["network", "dmz"]` from the parsed text (the server parses it; the browser doesn't build YAML).

Actions, beside the title:

- **Deploy router** (operators): the same run as the router's own Deploy host.
- **Remove DMZ** (operators): disabled while hosts are in it, with their names and a **Move to LAN** link for each (the existing Move flow). Otherwise a confirm, then `{op: "delete", path: ["network", "dmz"]}`. Its text says the router's next deploy removes its card, and that the bridge stays.

### The VPN panel

A click on the VPN node selects it, with the selection id `<network>/vpn`.

- **Settings**: `cidr`, `port` and `endpoint` from the `vpn` schema in `router.json`.
- **Peers**: a table of name, address, and where its key comes from ("made by the deploy" or "its own public key"), with:
  - **Add peer…**: name, address (the next free one in the subnet), and a choice: *The device makes its own key* (paste its public key; recommended, decision 6) or *The deploy makes one*. One `append` to the router's `settings.vpn.peers`.
  - **Remove** on each row: a confirm, then a `delete` of that peer. Its text says the router's next deploy drops it from `wg0` and deletes its key files (decision 7), so a later peer with the same name gets a new key.
  - **Client file…** on each row: section 4.
- **YAML**: the `vpn:` block as text, applied as a `set` of the router's `settings.vpn`.

Actions: **Deploy router**, and **Remove VPN** (a confirm, then a `delete` of `settings.vpn`). Its text says the next router deploy takes `wg0` down and every client stops working.

### The router's panel

It gets two lines under its interfaces, each opening its panel or its dialog:

- "DMZ: 10.1.1.0/24 on vmbr4 →", or "No DMZ. Add one…"
- "VPN: 10.201.0.0/24, 2 peers →", or "No VPN. Add one…"

Its Host settings tab stops listing `vpn` under "Set in the YAML tab" and links to the VPN panel instead.

## 4. Getting a client file to a device

A peer's `<peer>.conf` holds its private key. It's written by the router's deploy, in `secrets/<network>/vpn/` on the machine that ran the deploy: the UI machine when the UI ran it, a workstation when someone ran `ansible-playbook` there. The UI never returns a secret without a guard, so:

1. **The device makes its own key** (the default in Add peer…). The user generates a key pair on the device (`wg genkey | tee key | wg pubkey`, or the WireGuard app's *Generate keypair*) and pastes the public key into the peer's form (`public_key`, already supported). The deploy then writes a client file with a placeholder where the private key goes, which has nothing secret in it. The panel's **Client file…** shows that file in the open, with its placeholder, for the user to finish on the device. The UI never sees a private key.
2. **A key the deploy made.** **Client file…** is for admins, and asks for a fresh authenticator code, as the Secrets tab's **Show…** does. It shows the file as text with a **Download** button and a QR code (for the WireGuard mobile apps), and logs the account, network and peer name in `ui-state/secrets.log`, never the file. The code is good for five minutes, as there. If the UI machine has no file for the peer (the deploy ran elsewhere, or hasn't run since the peer was added), it says so and names the folder, rather than offering anything.

The QR code is drawn in the browser from the text the endpoint returned. It's never an image the server keeps, and the file isn't cached (`Cache-Control: no-store`).

## 5. Changing and removing

### The DMZ

| Change | What the deploys do | What the panel says |
|---|---|---|
| Add | router: bridge, card (hotplugged), rules, DNS | "Deploy the router, then the hosts you put in it." |
| `dhcp`, `reserved` | router only | "Deploy the router." |
| `cidr`, `gateway` | validation refuses every DMZ host whose address is outside the new subnet, so each needs a new `ip` first; then router, then each host (a re-address) | Lists the hosts that need a new address, before the change is made |
| `bridge` | router's card moves to the new bridge; each DMZ host's `net0` moves on its own deploy, which looks for it on the old bridge first (a 60-second wait), then moves its card (N0.1) | "Every DMZ host loses its network until it's redeployed. The old bridge stays." |
| Remove | refused with hosts in it; router's card removed (net2 in `nics_absent`, N0.1); bridge kept. The hosts' moves to the LAN must be **deployed** before the DMZ goes: a host's deploy finds it at its old address through the router's DMZ card. The router's deploy refuses while a VM still has a card on the DMZ's bridge, and names them (N0.1) | "Move them to the LAN, save and deploy each, then remove the DMZ and deploy the router." |

### The VPN

| Change | What the deploys do | What the panel says |
|---|---|---|
| Add | router: its key, each generated peer's key and client file, `wg0` | "Deploy the router, then get each client file to its device." |
| Add a peer | router: its key if generated, its client file, `wg0` | the same, for that peer |
| Remove a peer | router: `wg0` without it; its key files deleted (decision 7) | "It can't connect after the router's next deploy." |
| `cidr` | validation refuses peers' addresses outside it, so each needs a new `ip`; router; every client file changes | Lists the peers that need a new address; "Every client file has to be handed out again." |
| `port`, `endpoint` | router; every client file changes | "Every client file has to be handed out again." |
| Remove | router: `wg0` down; the keys stay (decision 7) | "Every client stops working." |

## 6. Phases

### Phase 0: the running-network cases

On a throwaway copy of `networks/examples/test.yaml` with its `dmz:` block taken out, and only with the user's go-ahead (never agent-developer or VMs 301–310):

1. Deploy the router and one LAN host. Add the `dmz:` block by hand, deploy the router: the bridge is made, `ens20` appears without a reboot, `verify-network` passes.
2. Add a proxy with `zone: dmz` and an external route to the LAN host; deploy it; the route works.
3. Change `dmz.bridge`; deploy the router, then the proxy: note whether the proxy's `net0` moves and comes back. Fix it in this plan if it doesn't.
4. Move the proxy to the LAN, remove `dmz:`, deploy the router: `net2` is gone, `ens20` too, `verify-network` passes.
5. Add `settings.vpn` with two peers, one with its own `public_key`; deploy the router. Connect from the workstation with the generated peer's file; `wg show` lists both peers.
6. Remove the generated peer and deploy: `wg0` no longer lists it, and note what's left in `secrets/<network>/vpn/`. Add a peer with the same name and confirm it gets the old key back today (the reason for decision 7).
7. Change `endpoint`; deploy: the client files change, and the router's key doesn't.
8. Remove `settings.vpn`; deploy: `wg0` is gone, the port is closed, `verify-network` passes.
9. Destroy the network with `remove_bridge=true`, and delete its secrets folder.

Anything found broken is fixed here, before the UI offers it.

### Phase 1: the server side

- `networks/schema/network/dmz.json`: `bridge`, `cidr`, `gateway`, `dhcp` ({`start`, `end`, `lease_time`}), `reserved`, with descriptions and `x-advanced` on `reserved`. In a subfolder, so the host-type globs don't take it for a type. A test keeps its keys equal to `DMZ_KEYS` and its DHCP keys to the LAN's.
- Descriptions for each property of `vpn` in `router.json` and its `peers` items, and a `default` of 51820 on `port`. A test keeps its keys equal to `VPN_KEYS` and `VPN_PEER_KEYS`.
- The DMZ schema served with the others (`api.schema()` → `network.dmz`).
- `suggest_dmz(name)` and `suggest_vpn(name)` in `ui/server/networks.py`, beside `suggest_new`, served as `GET /api/networks/{name}/dmz/suggest` and `…/vpn/suggest`: bridge, subnets, gateway, DHCP range and port that no file uses, and the next free peer address for an existing VPN. Tests in `tests/test_ui_server.py`.
- `set` and `delete` of `["network", "dmz"]` and of the router's `settings.vpn` and its peers in the editor's changes, keeping comments (`tests/test_ui_editor.py`; the code may already allow any path).
- The diagram model: the `dmz` group gets `hosts` (names) and `rules` (its `dmz_rules`); the `vpn` node gets `cidr`, `port`, `endpoint` and `peers` (`name`, `ip`, `own_key`, never a key); the router node gets `dmz` and `vpn` fields (or `null`). Tests in `tests/test_diagram.py`. Backwards compatible for the Mermaid diagrams.
- `vpn-keys.yml` deletes the key and client files of peers that are no longer listed (decision 7), with a test of the list it works out.

### Phase 2: the palette items

- `{kind: "dmz"}` and `{kind: "vpn"}` in `PaletteItem`, their labels, icons and texts; the Network section; `targetsFor` and `changesFor` cases with Vitest tests.
- The two dialogs, filled from the suggest endpoints, with their next-steps text.
- Check in the dev server: drop each on the router of a network without one, of a network with one, on a home network (no items), keyboard Add….

### Phase 3: the DMZ and VPN panels

- Selecting the DMZ group and the VPN node: a hit area on the group's title and empty space, `tabIndex`, `aria-label`s ("DMZ of lab, 10.1.1.0/24 on vmbr4, 1 host"; "VPN of lab, 10.201.0.0/24, 2 peers"), the selection outline, Esc to clear. Code that reads `selected` as a host ID checks for the `/` first.
- `DmzPanel.tsx` and `VpnPanel.tsx`, with their tabs, Deploy router, Remove DMZ and Remove VPN, and the VPN's Add peer… and Remove.
- The router panel's lines.
- The checks in the d3-network-diagram skill's list (light and dark, 400px, keyboard only, viewer, reload).

### Phase 4: client files

- `GET /api/networks/{name}/vpn/peers/{peer}/client`: for a peer with its own key, its placeholder file, to operators; for a generated key, admins only, with a fresh authenticator code (the Secrets tab's check, reused), logged, `Cache-Control: no-store`. 404 with the folder's path when there's no file. Tests in `tests/test_ui_server.py`, including that a viewer and an operator get nothing secret, and that the log holds no key.
- **Client file…** in the VPN panel: the code prompt for generated keys, the file as text, Download, and a QR code drawn in the browser. The QR encoder is a small dependency, added only for this; check `npm run build` and the bundle's size.

### Phase 5: the editor and the new-network form

- The `dmz` section in the Form tab, and a `vpn` section in the router's host card, sharing the panels' form components. The Form tab's note drops "the DMZ" and "VPN" from the list of things edited in YAML.
- "With a DMZ" in the new-network form, filled from `suggest_new` (which already avoids every DMZ's bridge and subnet). No VPN there: the router's WAN side should be up first, and the panel adds it later.

### Phase 6: docs and a live check

- `networks/README.md` (DMZ: how to add one in the UI), `roles/router/README.md` (VPN: the UI's way, and the client file from the UI), `secrets/README.md` (the removed peer's files), `ui/README.md`, the d3-network-diagram and ui-frontend skills (the palette's Network section and the two panels).
- With the user's go-ahead: on a throwaway network, add a DMZ and a VPN from the palette, save, deploy the router; drop a proxy into the DMZ and add an external route; add a peer that makes its own key and one the deploy makes, and connect with each (the second through the guarded Client file…); then remove a peer, the VPN and the DMZ from their panels. Destroy the network and its bridges, and delete its secrets folder.

## 7. Decisions

| # | Question | Recommendation | Alternative |
|---|---|---|---|
| 1 | The selection id of the DMZ and VPN | `<network>/dmz` and `<network>/vpn` in the existing `selected` string: no host ID has a `/`, and `dmz` and `vpn` are valid host names, so `<network>.dmz` would clash | a separate selection state for groups and nodes, which keeps them apart by type but touches every `selected` prop |
| 2 | Where the palette items drop | on the router, as both hang off it | anywhere on the canvas: easier to hit, but every other drop has a definite target |
| 3 | `cidr`/`gateway` changes with hosts in the DMZ, or a VPN `cidr` change with peers | let validation refuse the addresses that no longer fit, and have the panel list those hosts or peers first | a re-address dialog that suggests a new `ip` for each: more work, and rare |
| 4 | The bridge after a DMZ is removed or moved | left in place, as `destroy-network` leaves bridges unless `remove_bridge=true`; the panel says so | remove it in the router's deploy when unused: a destructive change on Proxmox from an ordinary deploy |
| 5 | Bridges on Proxmox that no file names (left by tests, made by hand) | suggestions only avoid the files' bridges, as `suggest_new` does; the router's deploy uses an existing bridge as it is | ask Proxmox for its bridges (`GET /nodes/{node}/network`, needs `Sys.Audit`): safer suggestions, one more privilege to check |
| 6 | The default for a new peer's key | the device makes its own, and the user pastes its public key: no private key passes through the UI | the deploy makes it, as the YAML route does today: one step fewer, but the file has to be shown through the guard |
| 7 | Key files of removed peers, and of a removed VPN | the router's deploy deletes a removed peer's `.key`, `.pub` and `.conf`, so a peer added later with the same name (a replaced phone) gets a new key; a removed VPN's folder is kept, router key included, so adding it back keeps existing clients working until it's deleted by hand | keep everything, as today: a re-added name silently gets the old, possibly lost device's key |
| 8 | Who may see a generated client file | admins, with a fresh authenticator code and a log entry, as the Secrets tab | operators too: they can deploy the router anyway, but the file is a key into the network |
