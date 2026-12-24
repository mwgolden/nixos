# Plan: a transit gateway between isolated networks

Isolated networks can't reach each other today, and this is on purpose. Each router drops traffic from its LAN and DMZ to every private network (`settings.blocked_networks`). Validation refuses `reach:` and `uses:` entries that name a host on a sibling network ([ARCHITECTURE.md §8](../../ARCHITECTURE.md#8-security-requirements), decisions 20 and 22). The only ways out are the internet and one host and port on the upstream network.

Sometimes one network does need another: a build network pushing images to a registry on a shared-services network, or workstations on one network using postgres on another. For now the only option is to rebuild the service on each network, or move it to home.

This plan adds a **transit gateway**, modelled on AWS Transit Gateway:

- A new kind of network file, `type: transit`, describes a hub. It has one `transit_gateway` VM, a set of **attachments** (one per spoke network) and a set of **route tables**.
- Each attachment is **associated** with one route table. That table decides where traffic coming in from that spoke may go.
- An attachment's subnets are **propagated** into any number of tables. Tables can also hold **static routes**, including blackholes.
- Routing doesn't grant access on its own. A route only makes a path possible. A host still needs a `reach:` entry naming `<network>.<host>` and a port, as it does for upstream hosts today (decision 3).

## Progress

Done 2026-12-24, taking the recommended option of each decision in [section 3](#3-decisions). A transit network holds only its `transit_gateway`: shared services go on an ordinary isolated network that is attached like any other.

- [x] Phase 1: schema, route model and validation. `plugins/filter/transit.py` (effective routes, lookup, both-way path), `check_transit` and `check_transit_reach` in `network_config.py`, the transit `uses:` path, and the inventory's `transit`, `transit_rules_out`/`_in`, `transit_dns_records`, `attachments`, `route_tables` and the routers' `net3` and gateway's trunk cards. 55 tests in `tests/test_transit.py` on fixtures in `tests/fixtures/transit/` (kept apart so the other fixture tests don't change). Changed from the text below while building it:
  - The gateway's `ip` is its management address on the upstream, and it has no `wan_ip`. A transit network has `upstream` (the home network that card is on) and may have `security` (for administrators' SSH certificates). It still has no `gateway`, `nameserver`, `dhcp`, `dmz` or `reserved`.
  - VPN ranges were already in the overlap check across every network, so nothing was added for them.
  - `transit_gateway` isn't in `HOST_TYPES` yet: the validator accepts it on its own until phase 2 adds its role, schema and docs, which the host-types tests require of every type.
- [x] Phase 2: the transit gateway host type and its bridge. `roles/transit_gateway` (VLANs on a trunk card, a kernel table per route table chosen by `ip rule iif`, an `unreachable default` ending each table so a miss never reaches the main table's route to home, forwarding only between attachments), `transit_gateway` in `HOST_TYPES` with its schema and docs, `isolated_bridge_vlan_aware`, and `tag`, `trunks` and `proxmox_vm_nics_absent` in `proxmox_vm`. A stub gateway in `scripts/check-eval/eval-transit.yaml` with `eval` attached: `scripts/check-eval.sh transit_gateway router` evaluates on both templates (26.05, 26.11), and the nftables ruleset builds, so NixOS's `nft -c` passes. Policy routing itself is left for phase 8. Changed from the text below while building it:
  - Anti-spoofing is in its own table, `transit-antispoof`, at `prerouting` priority `raw`, not in the forward chain. The forward chain only sees new connections, so a forged packet matching another network's established connection would have got past it.
  - The reverse path check is off on the gateway: with policy routing it would drop every reply, since an attachment's table has no route back to its own network.
- [x] Phase 3: spoke routers. `ens21` (`net3`, tagged) with the link address and a route per other attached subnet via the gateway; `transit:` rules out and `transit in:` rules in, after the upstream rules and before the drops, then a drop of anything else from `ens21`; DNS records for reached hosts; the deploy requires the transit bridge (VLAN-aware) and checks `ens21`, the routes and every rule; `net3` is removed when the network is detached (phase 2's `nics_absent`). `scripts/check-eval.sh router` evaluates on both templates with `eval` attached. Rulesets built with NixOS's `nft -c` for four routers: a router that isn't attached gets a ruleset byte-identical to the one before this change; `lab` with DMZ, upstream, transit-out and transit-in rules together; `shared` with rules both ways. Tests in `tests/test_transit_router.py`.
- [x] Phase 4: deploy, destroy and checks. `-e transit_routers=true` on a transit network's `deploy-network` adds its attached routers as a last level (`network_config_deploy_batches`). `transit_reminders` (after `deploy-host` and `deploy-network`, beside the upstream reminder) names the gateway's routers after it deploys, both routers of a changed transit `reach:`, and a reached host's source routers, leaving out routers deployed in the same run. `destroy-network` and `destroy-host` refuse a gateway with attachments unless `-e force=true`; destroying an attached network says to remove its attachment; `remove_bridge` takes the transit bridge too. `network_verify`: transit rules from a host must answer, and SSH and other hosts' ports across the gateway must time out; `transit_drift_problems` compares the gateway's `ip rule` and tables, and every isolated router's transit rules and `ens21` routes, with the files (a detached router's leftovers included); the Proxmox check covers a card's `tag`, the gateway's `trunks` and a card that should be gone; the pre-flight refuses an existing transit bridge that isn't VLAN-aware. Tests in `tests/test_transit_checks.py`.
- [x] Phase 5: diagrams. A transit network's diagram: its upstream, the gateway in a `transit` group, an `attachment` node per attached network, a link per VLAN, a flow per route-table route between attachments and a blocked edge per blackhole, plus Markdown tables of attachments, each route table's effective routes and the rules across the gateway; the model carries `route_tables`. An attached network's diagram: a `transit` node linked to the router's `ens21` (also in its `interfaces`), `transit_host` nodes for hosts its rules reach or come from, flow and uses edges to them, and a "Transit gateway" section. Home's diagram shows the gateway's management card as a `router_ref`; the index links each transit network to its attachments. `network_diagram_targets` redraws the related networks' diagrams. Tests in `tests/test_transit_diagram.py`; the existing diagram fixtures are unchanged.
- [x] Phase 6a: web UI, reading and adding access. The Networks list shows a transit network's attachments and tables, and the gateway each network is attached to. A transit network's page has the topology (upstream, the gateway in its box, a row of attachments, route flows and blackholes), an **Attachments and route tables** tab, a **Route lookup** tab (`GET /api/networks/{name}/transit/lookup`, from `transit_path`), and an **Also redeploy the attached routers** option on its deploy. An attached network's map has the gateway and the hosts across it left of its upstream, cabled to the router's `ens21` jack, in a new `--zone-transit` colour; those nodes open their networks. The palette's **Transit access** adds a `reach:` and the matching `uses:`; the palette is hidden on transit networks. The host panel names both routers for rules across the gateway; the destroy and delete dialogs say a gateway with attachments is refused. Checked in a headless harness with the fixtures: the transit, lab and home maps and the tables tab. Changed from the text below while building it:
  - `deploy-network -e transit_routers=true` also takes the attached networks' run locks, through a new `nixlab_lock_also` (`plugins/callback/nixlab_lock.py`), so no other run changes those routers meanwhile. The UI server sets it; from a terminal, the playbook refuses `transit_routers` without it and names the value to pass.
  - The drop dialog lists every host on the other attached networks (not routers, OpenBao or the gateway), and leaves whether the tables carry the connection to the preview's checks, rather than working out routing in the browser.
- [x] Phase 6b: web UI, editing route tables. On the **Attachments and route tables** tab, operators change an attachment's table, a table's propagations (chips and a select), its static routes (a subnet to an attachment or a blackhole, and removing one) and add or remove tables, as changes to the page's draft, with the draft bar and review drawer there too. The routes shown are the draft preview's. `tests/test_ui_transit.py` runs the tab's change paths through the server's preview (comments kept) and a change the checks refuse. Checked in the harness at full width and at 420px.
- [x] Phase 7: docs. [networks/README.md](../../../networks/README.md#transit-networks) (the `type` and `upstream` rows, a Transit networks section, the dependency table, what is derived, what validation checks), [ARCHITECTURE.md](../../ARCHITECTURE.md) (§3.1, a new §4.3 Transit network with §4.4 after it, §8's separation, decision 23, two rows in §12.7's failure table), the root README (a Transit gateway section and the host type), [ui/README.md](../../../ui/README.md), [roles/network_verify/README.md](../../../roles/network_verify/README.md), the router's and the gateway's READMEs, and the d3-network-diagram and host-types skills.
- [x] Phase 8: live, on two test networks (2026-12-24), deployed from the workstation: `test` (VMs 901–904, with an extra LAN host `test-other`), `test2` (911–912) and `test-transit` (920, vmbr22), all on `nixos-2611`. Checked:
  - The deploys' own network checks passed: `test-web` reached `test2-web:80` through the gateway; SSH on `test2-web` timed out from every `test` host; port 80 timed out from `test-other` and `test-proxy`, which have no rule.
  - By hand: `test-web` fetched `http://test2-web.test2.home.arpa/` (200), the name answered by `test`'s router, and `test2-web`'s nginx log showed `10.9.0.11`, `test-web`'s own address: nothing NATed.
  - A blackhole for `test2-web` added by hand to the gateway's `from-test` table stopped the fetch. `verify-network -e network=test-transit` failed, naming the extra route and the host to redeploy. Redeploying the gateway put the table back, and the fetch worked again.
  - Packets sent from `test`'s router with a `test2` source address (a temporary `10.9.2.250` on its loopback) were dropped by the gateway: the `transit-antispoof` counter went from 0 to exactly 3.
  - `transit_routers=true` without `nixlab_lock_also` was refused before changing anything, naming the value to pass. With it, detaching `test2` (its attachment, its table and the `reach:` to it removed) redeployed the gateway and `test`'s router; redeploying `test2`'s router on its own removed its `net3` in Proxmox and every transit rule and route. The gateway's trunk then carried only VLAN 201. `verify-network` passed on all three networks.
  - `destroy-network` refused `test-transit` while `test` was attached. The three networks were then destroyed, bridges included (the last with `-e force=true`), and their files deleted.

  Fixed while doing it:
  - The Proxmox API refuses `bridge_vids` when creating a bridge. It isn't needed: a VLAN-aware bridge allows VLANs 2–4094 by default, so `isolated_bridge` only sets `bridge_vlan_aware`.
  - The VLAN interfaces failed to take their addresses ("Network is down"), because nothing brought the trunk card up: it has no address, and a live switch doesn't start an interface's unit the first time. Each VLAN's address unit now wants and follows `network-addresses-ens19`, and the deploy starts that unit first.
  - A gateway deploy left tables changed by hand as they were, since a switch restarts `transit-routes` only when its script changes. The deploy now restarts it every time.
  - One assertion in the gateway's checks was read by YAML as a mapping (it contains `transit: only`). `tests/test_transit_gateway.py` now checks that every role's `assert:` conditions are strings.

  Known limit: `transit_routers=true` redeploys the routers of networks attached now, so a router whose network was just detached needs its own deploy. `verify-network` on that network reports its leftover card and routes until it has one.

## 1. Target

```yaml
# networks/transit.yaml
network:
  name: transit
  type: transit
  # A VLAN-aware bridge with no physical port. Each attachment is one VLAN on it.
  bridge: vmbr20
  # Link subnets: each attachment's /30 comes from this range.
  cidr: 10.255.0.0/24
  # The home network the gateway's management card is on.
  upstream: home

  attachments:
    - network: lab
      vlan: 101
      link: 10.255.0.0/30        # tgw .1, lab's router .2
      route_table: spokes        # association: traffic from lab looks up "spokes"
      propagate: [lan]           # lab's subnets offered to tables: lan (default), dmz

    - network: workstation-lab
      vlan: 102
      link: 10.255.0.4/30
      route_table: spokes

    - network: shared
      vlan: 103
      link: 10.255.0.8/30
      route_table: services
      propagate: [lan, dmz]

  route_tables:
    # The spokes reach shared services, but not each other.
    - name: spokes
      propagations: [shared]
    # Shared services can answer every spoke.
    - name: services
      propagations: [lab, workstation-lab]
      routes:
        - cidr: 10.2.0.128/25    # workstation-lab's DHCP range: never
          blackhole: true

hosts:
  - name: tgw
    type: transit_gateway
    vm_id: 120
    # Its address on upstream, for management only: Ansible's SSH. Nothing
    # is forwarded to or from this card.
    ip: 192.168.1.20
```

```yaml
# networks/lab.yaml: a lab host using postgres on shared
  - name: ws
    type: workstation
    ip: 10.1.0.20
    reach:
      - {host: shared.postgres, port: 5432}   # through the transit gateway
    uses:
      - {host: shared.postgres, port: 5432}
```

| From → to | Before | After |
|---|---|---|
| `lab.ws` → `shared.postgres` tcp/5432 | dropped by lab's router | allowed: lab router → tgw (table `spokes`) → shared router |
| `lab.ws` → `shared.postgres`, other ports | dropped | dropped by lab's router (no `reach:`) |
| other `lab` hosts → `shared.postgres` | dropped | dropped by lab's router |
| `lab.*` → `workstation-lab.*` | dropped | dropped: `spokes` has no route to workstation-lab |
| `shared.*` → `workstation-lab` 10.2.0.128/25 | dropped | dropped: blackhole |
| any spoke → home, Proxmox, the tgw's management card | dropped | dropped |
| any spoke → another network's OpenBao | dropped | dropped: validation refuses the `reach:` |

Traffic isn't NATed (decision 4). `shared.postgres` sees 10.1.0.20, so its `allowed_networks` and logs name the real host.

### How a packet goes

```text
lab.ws 10.1.0.20
  │ ens19
lab router ── forward: "transit: ws → shared.postgres tcp/5432" accept
  │ ens21 10.255.0.2 (vlan 101) → via 10.255.0.1
tgw  tgw101 ── ip rule: iif tgw101 → table "spokes" → 10.4.0.0/24 via tgw103
  │ tgw103 → via 10.255.0.10 (vlan 103)
shared router ── forward: iif ens21, saddr 10.1.0.20 → 10.4.0.12 tcp/5432 accept
  │ ens19
shared.postgres 10.4.0.12
```

Replies come back the same way. Each router accepts them as `ct state established`, and the tgw needs `services` to route 10.1.0.0/24 back to lab. Validation checks both directions (section 2, "What validation refuses").

## 2. What exists and what has to change

| Area | Today | Change |
|---|---|---|
| Schema ([networks/README.md](../../../networks/README.md)) | `type: isolated` or `home` | `type: transit` with `bridge`, `cidr`, `attachments`, `route_tables`, and exactly one `transit_gateway` host. It has no `gateway`, `dhcp`, `dmz`, `upstream` or `security`, and no other host types. `reach:`/`uses:` targets may name `<network>.<host>` on a network that shares a transit gateway. |
| Route model (new, `plugins/filter/transit.py`) | — | Pure functions shared by validation, the inventory, diagrams and the UI. `transit_effective_routes(transit, configs)` gives each table's routes (propagated + static, with where each one came from). Static routes win over propagated ones with the same prefix, and the longest prefix wins, as in AWS. `transit_lookup(transit, configs, src_network, dst_ip)` gives the table, the route and the result: an attachment, `blackhole` or `no route`. `transit_path(…, src_ip, dst_ip)` checks the lookup both ways. |
| Validation ([network_config.py](../../../plugins/filter/network_config.py)) | `check_network`, `check_reach`/`check_upstream_reach`, `check_use_target` refuse sibling networks | A new `check_transit`: attachment networks exist, are `isolated`, are attached once per gateway and to one gateway at most (decision 6). VLANs are 2–4094 and unique. Each `link` is a /30 inside `cidr` that doesn't overlap another link. Tables are named, every association and propagation names an attachment, and static routes fall inside an attached network's subnets (decision 8). Overlap checks cover each attachment's DMZ and VPN subnets. Qualified targets on a sibling network go through a new `check_transit_reach`. |
| Inventory (`network_config_inventory`) | `network.upstream_rules` | For a transit network: `transit.attachments` with link addresses, interface names and each table's effective routes. For each attached network's router: `router_transit` (`vlan`, `link_ip`, `peer_ip`, `bridge`, `routes`: every other attached network's subnets, decision 7). `network.transit_rules_out` and `network.transit_rules_in` are built from `reach:` entries in every file, like `_upstream_rules`. Reached hosts get a `transit_reached_from` list. |
| Bridge ([isolated_bridge](../../../roles/isolated_bridge/)) | Creates a portless Linux bridge and checks that an existing one is isolated | A `isolated_bridge_vlan_aware` option (`bridge_vlan_aware yes`, `bridge-vids 2-4094`). The isolation check also checks VLAN awareness, so an ordinary bridge isn't reused by mistake. |
| VM cards ([proxmox_vm](../../../roles/proxmox_vm/) `proxmox_vm_nics`) | `{interface, bridge}`, added before start or hotplugged; never removed | Adds `tag` and `trunks` keys. `proxmox_vm_nics_absent` removes a card the project added, only on a VM with the project's tags (needed when an attachment is removed). |
| Transit gateway host type (new, `roles/transit_gateway/`) | — | net0 is management on `vmbr0`. net1 is a trunk on the transit bridge, with one VLAN interface `tgw<vlan>` per attachment carrying its link address. Policy routing uses one kernel table per route table, `ip rule iif tgw<vlan> lookup <table>`, and the static and propagated routes go in `via` the spoke router's link address, or as `blackhole`. There's no default route in any table, so an unmatched lookup gets `unreachable`. nftables: forward only between `tgw*` interfaces, never to or from ens18. It drops packets whose source isn't one of the ingress attachment's propagated subnets (anti-spoofing). Input: SSH on ens18 only. Schema `networks/schema/transit_gateway.json`, defaults and README as for other types, and registration in the lists that name types (see the [host-types](../../../.claude/skills/host-types/) skill). |
| Router vars ([router-vars.nix.j2](../../../roles/router/templates/router-vars.nix.j2), [defaults](../../../roles/router/defaults/main.yml)) | `dmzRules`, `upstreamRules` | `transit = { enable; address; prefixLength; peer; routes; }`, `transitRulesOut`, `transitRulesIn`, `transitHostRecords`. |
| Router NixOS ([configuration.nix](../../../roles/router/files/configuration.nix)) | ens18/19/20. Upstream rules come before the drops | ens21 (net3, on the transit bridge, tagged with the attachment's vlan) gets the link address and a static route per remote subnet via the tgw. Outbound rules: `iifname ens19/ens20 oifname ens21 ip saddr S ip daddr D proto dport P accept comment "transit: …"`. Inbound rules: `iifname ens21 oifname ens19/ens20 ip saddr S ip daddr D … accept`. Both go **before** the private-network drops, next to the upstream rules. ens21 isn't in NAT's `internalInterfaces` or `externalInterface`, so nothing is masqueraded. Input on ens21: nothing (no DNS or SSH from the transit side). |
| Router DNS | Records for own hosts and reached upstream hosts | Records for each reached transit host, by its full names, as for upstream hosts (decision 20's choice, repeated). |
| Router deploy ([configure.yml](../../../roles/router/tasks/configure.yml)) | Checks ens19/ens20 exist and each DMZ and upstream rule is in `forward-allow` | Requires ens21 when attached. Checks the transit rules' comments and the routes. When an attachment is removed: removes the routes, then the card. Stops with "deploy `<transit>` first" when the transit bridge doesn't exist yet. |
| Orchestration ([deploy-network.yaml](../../../playbooks/deploy-network.yaml), [destroy-network.yaml](../../../playbooks/destroy-network.yaml), host_deploy) | Bridge → router → openbao → hosts | Transit network: VLAN-aware bridge → tgw. Then it names the spoke routers to redeploy, unless `-e transit_routers=true` redeploys them in the same run (decision 7). Destroying a transit network refuses while it has attachments, unless `-e force=true`, and names the routers that would keep a dead card. |
| Checks ([network_verify](../../../roles/network_verify/)) | `reachable_targets` and `blocked_targets` per network | From each host with a transit `reach:`, the target's port must answer. From a host on the same network without the rule, the same target times out. Where a table has no route or a blackhole, a host's SSH on that network times out. On the tgw: `ip rule` and `ip route show table N` must equal the derived tables, or it reports drift. On spoke routers: the `transit:` rules must match the derived ones, or it reports "redeploy `<network>`'s router". |
| Uses ([HOST-DEPENDENCIES](HOST-DEPENDENCIES.md), `check_use_target`, `host_relations`) | A use of a sibling network's host is refused (no rule could open it) | Allowed when a transit path exists both ways. Without a matching `reach:` it's a warning that blocks the deploy (`deploy_blocked`), the same as any use the router would drop. With no path, it's still refused, and the error names the table that's missing a route. |
| Postgres client networks (`host_client_networks`) | Own network, VPN, upstream routers, DMZ sources | Plus the `/32` of each transit source that reaches the host. It isn't NATed, so this is the host itself. |
| Diagrams ([network_diagram.py](../../../plugins/filter/network_diagram.py)) | One diagram per network; `upstream_host` nodes | A diagram for the transit network: the tgw as hub, one node per attached network, edges labelled with the vlan and associated table, and tables of effective routes. Spoke diagrams get a `transit` node beside the upstream node and `transit_host` nodes for reached hosts, with `reach tcp 5432` edges, plus incoming edges on the target's network. |
| Web UI ([ui/web/src](../../../ui/web/src/)) | — | See [Web UI](#web-ui) below. |
| Docs | — | [networks/README.md](../../../networks/README.md) (`type: transit`, qualified targets, "What is derived"), `roles/transit_gateway/README.md`, [roles/router/README.md](../../../roles/router/README.md) (ens21, rule order), [ARCHITECTURE.md](../../ARCHITECTURE.md) (§3, §4: a new 4.3 "Transit network", §8's separation as amended, decision 23), the [ui-frontend](../../../.claude/skills/ui-frontend/) and [d3-network-diagram](../../../.claude/skills/d3-network-diagram/) skills. |
| Tests ([tests/](../../../tests/)) | `test_upstream_reach.py` and others | `tests/test_transit.py` (route model: propagation, static over propagated, longest prefix, blackhole, both-way paths), `tests/test_transit_validation.py` (each refusal below), `tests/test_transit_router.py` (vars, rules, routes), fixtures `tests/fixtures/networks/transit.yaml` plus two spokes. Every current file still validates unchanged. |

### Router forward chain, in order

1. DMZ → LAN rules (today)
2. `LAN → DMZ` accept (today)
3. Upstream rules (today)
4. **Transit rules, outbound then inbound (new)**
5. LAN → private networks drop (today)
6. DMZ → private networks drop (today)
7. **`iifname ens21` drop, with a counter (new, explicit)**
8. VPN accepts (today)
9. NAT's LAN → WAN accept (today)

Transit rules have to come before 5 and 6, because every spoke subnet is inside `10.0.0.0/8`. They match on `oifname`/`iifname "ens21"`, so a transit rule can't open anything on the WAN side.

### What validation refuses

- An attachment to a network that isn't `isolated`, that doesn't exist, or that's already attached to a gateway (decision 6).
- Two attachments with the same vlan, a vlan outside 2–4094, or a `link` that isn't a /30 inside `cidr` or overlaps another attachment's.
- A table nobody's associated with. This is a warning, not an error, since a table may be ready for later.
- A static route that isn't inside an attached network's subnets (decision 8), that points to an attachment not in the gateway, or that has both `attachment` and `blackhole`.
- A qualified `reach:` target on a sibling network when:
  - the networks don't share a gateway
  - the source's table doesn't route to the target (the error names the table and lookup result)
  - the target's table doesn't route back (named the same way)
  - the target is a router, an `openbao` host or the tgw.
- Overlapping subnets among everything attached, including DMZ and VPN ranges. Today `lab` and `workstation-lab` both use `10.201.0.0/24` for the VPN, and lab's is commented out. VPN ranges aren't propagated in this plan (decision 5), but they are checked so they can be later.
- A `transit` network with hosts other than one `transit_gateway`, or with `gateway`, `dhcp`, `dmz`, `upstream` or `security`.
- A `transit_gateway` host outside a `transit` network.

### Web UI

The server needs only the new filters. Draft preview and `diagram/preview` already run full validation and the diagram model. The overview already lists every network. Follows the [ui-frontend](../../../.claude/skills/ui-frontend/) and [d3-network-diagram](../../../.claude/skills/d3-network-diagram/) skills.

| Where | Change |
|---|---|
| Networks list ([Networks.tsx](../../../ui/web/src/Networks.tsx)) | Transit networks have their own group with a count of attachments and tables, and a badge on each attached network naming its gateway. |
| Transit page (new) | Four tabs, the same pattern as the Templates page. **Attachments**: network, vlan, link addresses, associated table, what it propagates, router deploy state. **Route tables**: one card per table with its effective routes (CIDR, target attachment or blackhole, source: propagated from X / static), like the AWS console. **Route lookup**: pick a source host and a destination host or IP, and see the table used, the matching route, the result, and the return path, all from `transit_lookup`. This is also where a refused `reach:` is explained. **YAML**: the editor as for any network. |
| Route table editing | Phase 6b, after the page reads well. Add/remove propagations and static routes as draft changes, previewed and validated through the editor's path. Until then the YAML tab edits them. |
| Topology ([NetworkGraph.tsx](../../../ui/web/src/diagram/NetworkGraph.tsx), [layout.ts](../../../ui/web/src/diagram/layout.ts)) | Transit network: the hub in the centre and attached networks around it, edges coloured by associated table. Clicking a network opens it. Spoke networks: a `transit` node beside the upstream node, and `transit_host` nodes in a row beside it, which open the target network with that host selected and aren't `selectable`, like `upstream_host`. |
| Palette ([Palette.tsx](../../../ui/web/src/diagram/Palette.tsx), [drop.ts](../../../ui/web/src/diagram/drop.ts)) | A **Transit access** item (`{kind: "transit_reach"}`), shown only on attached networks. The drop dialog lists hosts on networks the source's table routes to, minus routers, OpenBao and the tgw, with port and protocol. `changesFor` appends to `reach:` and `uses:`, as Upstream access does. |
| Host panel ([HostPanel.tsx](../../../ui/web/src/diagram/HostPanel.tsx)) | The Traffic list shows transit rules to and from the host. On a reached host, the routers to redeploy when its address changes (from `transit_reached_from`). |
| Destroy ([Destroy.tsx](../../../ui/web/src/Destroy.tsx)) | Destroying a reached host lists the networks whose `reach:` names it. Destroying a transit network lists its attachments and the routers that keep a card until redeployed. |

## 3. Decisions

1. **Data plane: a gateway VM, or routes compiled into the spoke routers?**
   - (a) **A `transit_gateway` VM (recommended).** A compromised spoke router can only send to the tgw, and the tgw enforces the tables, so the route tables are a real enforcement point, as they are in AWS. The cost is one more small VM and a single point of failure (decision 9).
   - (b) Spoke routers on one shared bridge, with the tables compiled into each router's routes and rules. There's no extra VM, but every router shares a layer-2 segment with every other one, and a compromised router ignores its own tables.
   - (c) Routes between routers' WAN addresses across the home LAN. Transit traffic would cross `vmbr0`, where any home device can see or inject it. This breaks "isolated networks must not be bridged to the home LAN" in spirit.

2. **Transit links: one VLAN-aware bridge, or a bridge per attachment?** Recommended: **one VLAN-aware bridge**. Each spoke router gets a card tagged with its attachment's vlan, and the tgw gets one trunk card with a VLAN interface per attachment. Adding an attachment doesn't add a card to the tgw, so there's no limit on Proxmox card count and no interface naming past `net5`. Spokes can't see each other at layer 2. A bridge per attachment would reuse `isolated_bridge` unchanged, but each new spoke would hotplug a new card on the tgw, and interface names stop being predictable after a few.

3. **Does a route grant access, or only make it possible?**
   - (a) **Routes bound reachability, and per-host `reach:` entries open it (recommended).** This matches principle 11 ("enabling a service must not broaden network access") and §8 ("derived from explicit requirements"). It reuses `reach:`/`uses:` and their checks. AWS does the same split, with routes in the TGW and security groups on the hosts.
   - (b) AWS's routing alone: if routes exist both ways, everything flows. This is simpler to explain, but one table change exposes every port of every host on a network.
   - (c) (a) plus a network-wide escape such as `reach: [{network: shared}]` for "anything on shared". This can be added later if per-host entries get repetitive. Decision 2 of UPSTREAM-REACH made the same call.

4. **NAT across the gateway?** Recommended: **none**. Destinations see real source addresses, so postgres `allowed_networks`, logs and checks can name hosts. Subnets already have to be unique across networks, so nothing overlaps. Masquerading at the spoke router would hide the source and make the inbound rules on the target router impossible to write per host.

5. **What can attach, and what does it propagate?** Recommended: **isolated networks only**. They propagate their LAN by default and their DMZ only when `propagate: [lan, dmz]` says so. Home can't attach: its hosts use the home router as gateway, which this project doesn't manage, and they already have upstream reach (decision 20). VPN ranges aren't propagated for now, so a VPN client reaches its own network only, as today.

6. **Where is an attachment declared, and how many gateways can a network have?** Recommended: **everything in the transit network's file**: attachments, associations, propagations and static routes. The spoke files only gain `reach:` entries. All routing can then be read in one place, as in the AWS console, and the transit file is the only file that changes routing. A network attaches to **at most one** gateway, so a spoke router has one ens21 and one set of transit routes. Several gateways or gateway peering are out of scope.

7. **Which deploys change spoke routers?** Spoke routers route **every other attached network's subnets** to the tgw, whatever the tables say, and the tgw decides. So a route table change only needs the tgw redeployed. A spoke router needs a redeploy when an attachment is added or removed, or when a `reach:` entry from or to its network changes. That second case may come from another network's file, so decision 6 of UPSTREAM-REACH applies again. Recommended: **deploying a transit network or a changed `reach:` names the routers to redeploy**, and `-e transit_routers=true` (a checkbox on the UI's deploy dialog) redeploys them in the same run. `verify-network` flags any router whose live transit rules differ from the derived ones. The alternative, always redeploying affected routers, makes one network's deploy touch others without asking, which nothing in the project does today.

8. **Static routes outside the attached subnets, such as `0.0.0.0/0` → a shared egress or inspection network?** Recommended: **refuse for now**. A default route through another network changes every spoke's internet path and its router's NAT, and would need its own plan. Static routes only narrow or redirect within attached subnets, and blackholes do the narrowing.

9. **Availability.** Recommended: **one tgw VM, no failover**. If it's down, transit traffic stops and each network keeps working on its own, internet included. This goes in ARCHITECTURE's failure table. Redundancy (two tgws, VRRP) is out of scope.

10. **Default association and propagation tables?** AWS can put every new attachment in a default table automatically. Recommended: **no**. Every attachment names its table, and a network appears in a table only through `propagations:`. Adding an attachment then never gives an existing network a new route by itself.

## 4. Phases

1. **Schema, route model and validation.** `plugins/filter/transit.py`, `check_transit`, `check_transit_reach`, the uses change, overlap checks, the inventory additions. Tests. `validate-network.yaml` passes on every current file, which has no transit network.
2. **Transit gateway host type and its bridge.** VLAN-aware `isolated_bridge`, `tag`/`trunks`/removal in `proxmox_vm`, `roles/transit_gateway` with its schema and registration. Build its `configuration.nix` in the `nixos-lab` container for zero, one and three attachments with static, propagated and blackhole routes. `nft -c` passes. Policy routing is checked by `ip route get … iif tgwN` in a NixOS VM test if it's cheap, otherwise in phase 8.
3. **Spoke routers.** ens21, routes, transit rules in and out, DNS records, the deploy's checks, card removal on detach. Build `configuration.nix` for: not attached (output identical to today's), attached with no rules, and attached with rules in both directions together with DMZ and upstream rules.
4. **Deploy, destroy and checks.** Orchestration and its order, the redeploy reminder and `transit_routers`, destroy guards, `network_verify` targets and drift checks, `host_client_networks`.
5. **Diagrams.** The transit network's diagram and tables, and the `transit` and `transit_host` nodes on spoke diagrams.
6. **Web UI.** (a) Networks list, the Transit page (attachments, route tables, route lookup), topology, palette item, host panel, destroy dialogs. (b) Route table editing. Typecheck and build, and check in the headless harness with the test fixtures. Build in Docker (no npm here).
7. **Docs.** READMEs, skills, ARCHITECTURE §3, §4, §8 and decision 23.
8. **Live, on two test networks.** Copy [examples/test.yaml](../../../networks/examples/test.yaml) to `test` and a second `test2` (its own bridge, subnet, VM IDs and `wan_ip`), and add a `test-transit` with both attached. Never use agent-developer or VMs 301–310.
   - Give `test.test-web` a `reach:` to a host on `test2` on one port, deploy, and check:
     - the port answers
     - another port times out
     - a `test` host without the rule times out
     - the target logs `test-web`'s real address
   - Remove `test2` from `test`'s table and redeploy the tgw only: the port times out, and validation already refused the `reach:` before the deploy.
   - Add a blackhole for the target's /32: it times out.
   - Detach `test2`, redeploy the tgw and `test2`'s router: ens21 and its routes are gone.
   - Destroy `test-transit` and check the guard.

## 5. Out of scope

- Attaching home, VPN ranges, or anything outside this project's isolated networks.
- Default routes or egress through another network (decision 8).
- Several gateways, gateway peering, and a network attached to two gateways.
- Failover for the tgw (decision 9).
- Multicast, IPv6, and per-attachment bandwidth limits.
- Network-wide `reach:` (decision 3c), until per-host entries prove repetitive.
