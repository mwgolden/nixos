# Plan: limiting who can use a port forward

An `expose:` entry forwards a port on an isolated network's router to one of its hosts. Today anything that can reach the router's WAN address can use it: every device on the home LAN, phones and guests included, and the internet too if the home router forwards the port. Postgres on lab is reachable this way from anything on home. Most forwards are only meant for one or two machines, such as a workstation or the UI machine.

This plan adds an optional `from:` list to an `expose:` entry. With it, the router forwards the port only for those sources and drops everything else before NAT. Without it, nothing changes.

The [transit gateway](../TRANSIT-GATEWAY.md) gives isolated networks per-host, per-port access to each other. This gives home → isolated access the same per-source limit, while keeping its NAT and port-forward model: home is mostly devices this project doesn't manage, and they can't be given routes to the isolated subnets.

## Progress

Done on `feature/expose-from`. The recommended choice was taken for each decision in [section 3](#3-decisions).

- [x] Phase 1: schema, validation and inventory
- [x] Phase 2: router
- [x] Phase 3: checks, client networks and diagrams (client networks were done in phase 1)
- [x] Phase 4: web UI
- [x] Phase 5: docs
- [x] Phase 6: live, on the test network (2026-12-23), deployed from the workstation (192.168.1.114, not a managed host): `test` (VMs 901–903) with `test-web` exposing port 80 as the router's 8080, `from: [home.ws]`. Checked:
  - Validation warned that the forward leaves out the UI machine's address (192.168.1.2).
  - The router's deploy found the rule in `inet expose-from`, and its verify reported the forward "limited to 192.168.1.19/32; this machine, 192.168.1.114, isn't one, so it times out, as it should".
  - By hand: from `home.ws`, `http://192.168.1.90:8080/` gave 200; from the workstation it timed out. The rule's counter went from 5 (the deploy's own check) to 10 (the workstation's SYN retries), and not for `home.ws`.
  - `verify-network -e network=test` passed.
  - With `from:` removed and the router redeployed, the deploy found no `expose-from` table, as it should, and both machines got 200.
  - The network was destroyed, bridges included, and its file deleted.

  Fixed while doing it: the webserver role's verify used `router_ip` without defining it, so a webserver with an `expose:` of port 80 failed its deploy (before this plan too). It is defined now, the message names a limited forward's sources, and `tests/test_expose_from.py` checks every role whose verify uses `router_ip` defines it.

## 1. Target

```yaml
# networks/lab.yaml (upstream: home)
  - name: postgres
    type: postgres
    ip: 10.1.0.12
    expose:
      - port: 5432
        from:
          - home.ws              # a host on the upstream network, by host ID
          - 192.168.1.50         # an address: a laptop this project doesn't manage
          - 192.168.1.64/28      # or a subnet
      - port: 9187               # no from: anyone on home, as today
```

| From → to | Before | After |
|---|---|---|
| `home.ws` (192.168.1.19) → router 192.168.1.13:5432 | forwarded to postgres | forwarded to postgres |
| 192.168.1.50 → :5432 | forwarded | forwarded |
| any other home device → :5432 | forwarded | dropped, before NAT |
| anything → :9187 | forwarded | forwarded (no `from:`) |
| anything → the router's other ports | as today | as today |

A dropped connection times out: it never reaches postgres, which never logs it. The router counts the drops, so `nft list table inet expose-from` shows what it turned away.

## 2. What exists and what has to change

| Area | Today | Change |
|---|---|---|
| Schema ([networks/README.md](../../../networks/README.md)) | `expose:` entries take `name`, `proto`, `port` and `wan_port` | Adds `from`: a non-empty list of sources. Each is a host ID on the network's upstream (`home.ws`), an IPv4 address or a subnet. Without it, anyone may use the forward. |
| Validation ([network_config.py](../../../plugins/filter/network_config.py) `check_expose`, `EXPOSE_KEYS`) | Checks names, ports, protocols and router ports already taken | `from` is a non-empty list with no repeats. A host ID must name a host on this network's upstream that isn't a router of another network, checked in `run()` once every network's hosts are known, as for `reach:`. An address or subnet must parse, with host bits zero for a subnet. A source outside the upstream's `cidr` is a warning, not an error (decision 3). A source that covers the router's own `wan_ip` is refused: the router never forwards to itself. |
| Inventory (`_expose_entries`, `network.port_forwards`) | `{name, host, zone, proto, wan_port, lan_ip, lan_port}` | Adds `from`: the sources as addresses and subnets, host IDs resolved to `<ip>/32`, sorted, without duplicates; `[]` for anyone. The forwards to the proxy for external routes have `from: []` (decision 4). |
| Router vars ([router-vars.nix.j2](../../../roles/router/templates/router-vars.nix.j2)) | `portForwards = [ { name; proto; wanPort; lanAddress; lanPort; } ]` | Adds `from = [ "192.168.1.19/32" ... ];` to each. |
| Router NixOS ([configuration.nix](../../../roles/router/files/configuration.nix)) | `networking.nat.forwardPorts`, which has no source option, and the firewall's `ct status dnat accept` lets every forwarded connection through | A table of its own, `expose-from`: a filter chain on `prerouting` at priority `dstnat - 10`, so it runs before the NAT module's DNAT. For each forward with sources: `iifname "ens18" <proto> dport <wanPort> ip saddr != { <from> } counter drop comment "expose from: <name>"`. Empty when no forward has sources, so the ruleset doesn't change for files without `from:`. The DNAT itself stays the NAT module's. |
| Router deploy ([configure.yml](../../../roles/router/tasks/configure.yml)) | Checks each forward is in `nixos-nat pre` | Also checks each limited forward's `expose from:` rule is in `expose-from`. |
| Router verify ([verify.yml](../../../roles/router/tasks/verify.yml)) | Tries each TCP forward from this machine, and reports one that doesn't answer | A limited forward that doesn't list this machine's address is expected to time out, and is reported as "limited to <sources>; this machine isn't one, so it times out, as it should", not as broken. One that answers when it shouldn't is a problem. |
| Network checks ([network_verify](../../../roles/network_verify/) `summary.yml`) | Tries the router's ports that no forward uses, from this machine | Unchanged for those. For each limited forward, the same expectation as the router's verify: answer if this machine is in `from:`, time out if not. It can only test from this machine. Testing from a source that isn't allowed would need another vantage point (decision 5). |
| Postgres client networks (`host_client_networks`) | A host with `expose:` entries lets in the whole upstream subnet | When every `expose:` entry of the host has `from:`, its client networks are those sources (decision 6). The upstream subnet stays when any entry has no `from:`. `settings.allowed_networks` still overrides both. |
| Diagrams ([network_diagram.py](../../../plugins/filter/network_diagram.py)) | `port forward tcp 192.168.1.13:5432` edges from the upstream; a Port forwards table | The edge label adds `from home.ws, 192.168.1.50`. The table gains a From column ("anyone" when empty). The host's `forward` service tile carries `from`. |
| Web UI ([ui/web/src](../../../ui/web/src/)) | The palette's **Port forward** dialog asks for port, router port, protocol and name | See [Web UI](#web-ui) below. |
| Docs | | [networks/README.md](../../../networks/README.md) (`expose:`, "What is derived", "What validation checks"), [roles/router/README.md](../../../roles/router/README.md) (port forwards, the `expose-from` table, the command to see its counters), [roles/network_verify/README.md](../../../roles/network_verify/README.md), [ui/README.md](../../../ui/README.md). |
| Tests | `tests/test_network_config.py`, `tests/test_dmz.py` cover `expose:` | New `tests/test_expose_from.py`: validation (each refusal and warning), the inventory's `from`, the rendered router vars, client networks, the diagram's label and table. The router configuration built with `nft -c` with and without limited forwards, and a router whose file has none gets a byte-identical ruleset. |

### Rule order

A forwarded connection then goes:

1. `expose-from` prerouting, priority `dstnat - 10`: a limited forward from a source not in its list is **dropped (new)**.
2. `nixos-nat pre`, priority `dstnat`: DNAT to the host (today).
3. The firewall's forward chain: `ct status dnat accept` (today).

The drop has to come before the DNAT. After it, the packet's destination is the host, and the forward chain's built-in `ct status dnat accept` comes before any rule the router adds there. Replies and established connections are matched as before; only new packets from a source that isn't allowed are dropped. A packet whose source is spoofed to an allowed address still gets in, but its replies go to the real holder of that address: as on any LAN, `from:` limits who can use a port, it doesn't authenticate them.

### What validation refuses

- `from` that isn't a non-empty list, or that lists a source twice.
- A host ID on a network other than this network's upstream, an unknown host, or a router.
- An address or subnet that doesn't parse, or a subnet with host bits set.
- A source that covers the router's own `wan_ip`.
- `from` on an `expose:` entry of a home network's host is refused already: `expose:` is for isolated networks.

Warned about, not refused:

- A source outside the upstream's `cidr` (decision 3).
- A limited forward that doesn't list the UI machine's address, so the deploy's checks can't reach it from there (only when the site says what that address is).

### Web UI

The server needs nothing new: the preview and the diagram model already run validation and `network_diagram_model`.

| Where | Change |
|---|---|
| Palette's **Port forward** dialog ([Palette.tsx](../../../ui/web/src/diagram/Palette.tsx), [drop.ts](../../../ui/web/src/diagram/drop.ts) `changesFor`) | An **Only from** field: chips of sources, each picked from the upstream's hosts (from the overview, as **Upstream access** lists them) or typed as an address or subnet. Empty means anyone, and the dialog says so. `changesFor` adds `from` only when it has entries. |
| Host panel ([HostPanel.tsx](../../../ui/web/src/diagram/HostPanel.tsx)) | The Traffic list's port forward lines name their sources. A forward with no `from:` gets a muted "anyone on <upstream>" note, and, on a postgres or OpenBao host, a hint to limit it. |
| Topology | The forward edge's label from the model. Nothing else changes. |
| Card tiles ([card.ts](../../../ui/web/src/diagram/card.ts) `tileOf`) | "forwarded from WAN :5432, from home.ws and 1 more". |

## 3. Decisions

1. **Where the limit goes: before NAT, in the forward chain, or on the host?** Recommended: **a prerouting filter before NAT**. That's the only place the router sees the WAN port, and the forward chain's built-in `ct status dnat accept` would accept the connection before any rule added there. The host's own firewall would also work, but only for hosts with a firewall the project writes, and it would let the router forward traffic it then drops. It would also keep the rule away from the port it is about.

2. **What a source can be.** Recommended: **host IDs on the upstream, addresses and subnets**. Host IDs keep the file readable and follow a host's address when it changes (the router is then redeployed, as for upstream reach). Addresses and subnets cover what the project doesn't manage: laptops, phones, a DHCP pool. Network names (`from: [home]`) are left out: the whole upstream is what no `from:` means already.

3. **Sources outside the upstream's subnet.** A home router may forward the router's port from the internet, or route a VPN's subnet to it. Recommended: **a warning, not an error**. It's legitimate but unusual, and is usually a typo.

4. **External proxy routes.** Their forwards (443 and 80 to the proxy) are made from `proxy:` entries, not `expose:`. Recommended: **leave them out for now**. An external route is meant to be public, and limiting one would be its own `external_from:` on the route, which can come later if it's wanted.

5. **Checking that the limit works.** The deploy runs on one machine, which is either in `from:` or not. Recommended: **check from that machine only, and the rule's presence**. If it isn't listed, a timeout is the expected result. If it is, an answer is. Testing from a second, disallowed source would need a probe on a home VM, which the checks don't have today. Phase 6 tests it by hand from two home hosts.

6. **Postgres's client networks.** Today a host with `expose:` entries lets in its whole upstream subnet, since forwarded connections keep their source address. Recommended: **narrow them to the sources when every entry has `from:`**, so postgres's `pg_hba` matches what the router lets through. When any entry has no `from:`, the upstream subnet stays. An explicit `settings.allowed_networks` overrides both, as today.

7. **A default for new forwards in the UI.** Recommended: **empty, meaning anyone, with a hint**. Files stay as they are, and nothing about an existing forward changes until someone adds `from:`. Defaulting new forwards to the operator's own address would be safer, but the UI doesn't know which home address a browser comes from: through the UI machine, every request looks like it's from there.

## 4. Phases

1. **Schema, validation and inventory.** `check_expose` and the `run()` check of host IDs, the warnings, `from` in `port_forwards`, `host_client_networks`. Tests. `validate-network.yaml` passes on every current file, none of which has `from:`.
2. **Router.** The vars, the `expose-from` table, the deploy's rule check, the verify's expectations. Build `configuration.nix` in the `nixos-lab` container with no limited forward (the ruleset must be byte-identical to today's) and with two, one TCP and one UDP. NixOS checks the ruleset with `nft -c`.
3. **Checks, client networks and diagrams.** `network_verify`'s summary, the diagram's label, table and tile fields.
4. **Web UI.** The **Only from** field, the panel's traffic lines, the tiles. Typecheck, test and build, and check the dialog and panel in the headless harness.
5. **Docs.** The READMEs listed above.
6. **Live, on the test network.** Copy [examples/test.yaml](../../../networks/examples/test.yaml), and give `test-web` an `expose:` of port 80 with `from:` naming one home host. Deploy, then check by hand:
   - from that host, the router's WAN port 80 answers
   - from another home host, it times out
   - the router's `expose-from` counter went up for the second one only
   - `verify-network` passes from this machine
   - removing `from:` and redeploying the router lets the second host in again, and the `expose-from` table is gone (the router has it only while a forward is limited)

   Never use agent-developer or VMs 301–310.

## 5. Out of scope

- `from:` on external proxy routes (decision 4).
- Testing from a disallowed source automatically (decision 5).
- IPv6: the routers don't forward it.
- Authenticating sources: `from:` limits addresses, as a LAN firewall does.
- Limits on the router's own ports (SSH, the VPN's UDP port), which have their own settings.
