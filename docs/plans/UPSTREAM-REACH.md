# Plan: reaching upstream hosts from an isolated network

An isolated network's router drops every connection from its LAN and DMZ to private networks (`settings.blocked_networks`), the home LAN included. That's on purpose: [ARCHITECTURE.md §8](../ARCHITECTURE.md#8-security-requirements) keeps lab hosts away from the home LAN. The drop is all-or-nothing, though. A service that would be better on home, such as gitea, can't be used from an isolated network without unblocking the whole home subnet. Narrowing `blocked_networks` by hand to leave out one address opens every port on that host and needs a long list of subnets that nobody checks.

This plan lets an isolated network's host reach one **upstream host on one port** through the router. It uses the same `reach:` setting that DMZ hosts already use for the LAN. The target is written as a host ID, `<upstream>.<host>`, so validation can check that it is a real host on the network's own `upstream`, and nothing else.

The first use is moving `gitea` from `agent-developer` to `home` ([section 6](#6-first-use-gitea-on-home)), but the feature doesn't depend on that move.

## Progress

Not started. Waiting on the decisions in section 3.

## 1. Target

```yaml
# networks/agent-developer.yaml (upstream: home)
hosts:
  - name: gitea-runner
    type: gitea_runner
    ip: 10.3.1.9
    reach:
      - host: home.gitea        # <upstream>.<host>: a host in networks/home.yaml
        port: 3000
      - host: home.gitea
        port: 22                # git over SSH

  - name: dev-workstation
    type: workstation
    ip: 10.3.1.3
    reach:
      - {host: home.gitea, port: 3000}
      - {host: home.gitea, port: 22}
```

| From → to | Before | After |
|---|---|---|
| `agent-developer.gitea-runner` → `home.gitea` tcp/3000, tcp/22 | dropped | allowed |
| `agent-developer.gitea-runner` → `home.gitea` other ports | dropped | dropped |
| any other `agent-developer` host → `home.gitea` | dropped | dropped |
| any `agent-developer` host → rest of home, other networks, Proxmox | dropped | dropped |
| home → `agent-developer` | `expose:` only | `expose:` only (unchanged) |

The router masquerades the connection, as it does for internet traffic, so `home.gitea` sees it as coming from the router's `wan_ip` (192.168.1.31), not from 10.3.1.9.

## 2. What exists and what has to change

| Area | Today | Change |
|---|---|---|
| Schema ([networks/README.md](../../networks/README.md)) | `reach:` only on `zone: dmz` hosts; `host` is a LAN host of the same network | `host` can also be `<upstream>.<host>`, on any non-router host of an isolated network, in either zone. A bare name keeps today's meaning and rule (DMZ only). |
| Validation ([network_config.py](../../plugins/filter/network_config.py) `check_reach`, the `pending_reach` loop in `run()`) | Rejects `reach` outside the DMZ; target must be a LAN host of the network | Split on the target's form. A qualified target must name the network's `upstream`, an existing non-router host there, not an `openbao` host (decision 4). Port and proto are checked as now. A warning when the port isn't one the target is known to listen on (decision 5). Error on `reach` with a qualified target on a home network: home hosts reach each other already. |
| Inventory (`network_config_inventory`) | `network.dmz_rules` from `_dmz_rules` | Add `network.upstream_rules`: `{name, src_host, src_ip, src_zone, dst_host (the ID), dst_ip, proto, port}`, without duplicates, sorted like `dmz_rules`. Home hosts that are reached get a list of who reaches them (`reached_from`, the routers' `wan_ip`s), for postgres and the reminder in decision 6. |
| Router vars ([router-vars.nix.j2](../../roles/router/templates/router-vars.nix.j2), [defaults](../../roles/router/defaults/main.yml)) | `blockedNetworks`, `dmzRules` | `upstreamRules = [ { name; srcAddress; iface; dstAddress; proto; port; } ]` from `router_upstream_rules` |
| Router NixOS ([configuration.nix](../../roles/router/files/configuration.nix)) | `extraForwardRules` (`mkBefore`): DMZ rules, `LAN → DMZ`, then the private-network drops | Each upstream rule as `iifname "<ens19 or ens20>" oifname "ens18" ip saddr S ip daddr D <proto> dport P accept comment "upstream: <name>"`, placed **before** the drops. Nothing else changes: NAT already masquerades on `ens18`, and replies are accepted by the established rule. |
| Router DNS (dnsmasq) | Records for the network's own hosts | Records for each reached upstream host, as `<host>.<upstream domain>` (decision 3). Only reached hosts, so the router doesn't publish home's inventory. |
| Router deploy ([configure.yml](../../roles/router/tasks/configure.yml)) | Checks each DMZ rule's comment is in `forward-allow` | The same check for each upstream rule. |
| Postgres client networks (`host_client_networks`) | Own network, VPN, upstream when exposed, DMZ sources | A home host also gets each router in its `reached_from` as a `/32`, because that is the source address it sees. |
| Network checks ([network_verify](../../roles/network_verify/), `reachable_targets`, `blocked_targets`) | `reachable_targets` is empty without a DMZ. `blocked_targets` checks home's gateway, Proxmox, other networks' gateways and every other OpenBao. | `reachable_targets`: every TCP upstream rule from this host must get through (a refusal counts, as now). `blocked_targets`: for each reached upstream host, port 22 must time out unless a rule allows it, the same SSH trick the DMZ checks use. Also from a host on the same network **without** a rule, so the rule is shown to be per host. |
| Diagrams ([network_diagram.py](../../plugins/filter/network_diagram.py)) | DMZ rules as `reach` edges; one `blocked` edge from LAN to upstream | A node for each reached upstream host inside the upstream group, and a `reach tcp 3000` edge to it. The rules table lists them. Home's diagram shows an incoming edge from the router (decision 7). |
| Teardown | — | Nothing. Rules live in the router's config, so destroying the source host and redeploying the router removes them. |
| Web UI | `reach:` is edited in the YAML tab ([Editor.tsx](../../ui/web/src/Editor.tsx)) | Nothing. Validation shows errors there as for any other setting. |
| Docs | | [networks/README.md](../../networks/README.md) (`reach`, the DMZ access table, "What is derived"), [roles/router/README.md](../../roles/router/README.md) (rule order, the `nft` check), a decision in [ARCHITECTURE.md §11](../ARCHITECTURE.md#11-architectural-decisions). |
| Tests ([tests/](../../tests/)) | `tests/test_dmz.py` covers `reach:` | New `tests/test_upstream_reach.py`: validation (each refusal below), inventory rules, router vars, client networks, verify targets, diagram edges. Fixtures: add a reached host to `tests/fixtures/networks/home.yaml` and a reach entry to `lab.yaml`. |

### Rule order

The forward chain then reads, in order:

1. DMZ → LAN rules (today)
2. `LAN → DMZ` accept (today)
3. **Upstream rules (new)**
4. LAN → private networks drop (today)
5. DMZ → private networks drop (today)
6. VPN accepts (today)
7. NAT's LAN → WAN accept (today)

Upstream rules must come before 4 and 5, because every upstream address is inside `192.168.0.0/16`. They match on `oifname "ens18"`, so a rule can't be used to reach anything that isn't routed out of the WAN card.

### What validation refuses

- A qualified `host` whose network isn't this network's `upstream`. For example `lab.gitea` from `agent-developer`, which would be one isolated network reaching another. The DMZ plan and NETWORK-SECURITY already rule that out.
- A qualified `host` that doesn't exist, or is a router (`<other>.router` has a `wan_ip` on home, but it's another network's host, not home's).
- An `openbao` target (decision 4).
- `reach` on a router, or a qualified `host` on a home network.
- A target the router's `blocked_networks` doesn't cover gets a warning, not an error: the rule changes nothing, so it is probably a mistake.
- Duplicate entries are dropped silently, as for DMZ rules.

## 3. Decisions

1. **Syntax: extend `reach:` with host IDs, or add a new `upstream_reach:` setting?** Recommended: **extend `reach:`**. It's one idea ("this host may open this port on that host"), the `<network>.<host>` ID is already how hosts are named across networks (`home.openbao` in `security:`), and the bare/qualified split makes the direction obvious. The cost is that `reach:` on a LAN host is allowed only with qualified targets, which the error message has to explain.

2. **Per host, or also network-wide?** Several hosts may need the same target (runner, workstations, monitoring). Recommended: **per host only** for now. Each rule names its source, so the router's rules and the checks stay exact, and the repetition is a few lines. A `network.reach:` for "every LAN host" can be added later if it turns out to be common.

3. **DNS for reached hosts.** The router forwards names outside its domain to public resolvers, so `gitea.home.home.arpa` doesn't resolve from agent-developer today, and TLS certificates from home.openbao carry that name. Recommended: **add records for reached upstream hosts only**, `<host>.<upstream domain>` → its `ip`. Cheap, and it means clients can use the name the certificate is for.

4. **May an isolated network reach home's OpenBao?** [NETWORK-SECURITY.md](completed/NETWORK-SECURITY.md) (4.4) and `blocked_targets` say an isolated network has no business with another network's OpenBao. Hosts get certificates and CA keys at deploy time, so they never need it. Recommended: **refuse `openbao` targets**, so `reach:` can't undo that decision by accident. If it is ever needed, it should be its own decision.

5. **Check the port against the target?** The diagram code already knows the ports a host is reached on (its type's defaults, `settings`, `proxy:`). Recommended: **warn** when the port isn't one of them, plus 22. Not an error, because a role may listen on ports the project doesn't record.

6. **When the upstream host changes.** Rules use addresses, so changing `home.gitea`'s `ip` leaves agent-developer's router with a stale rule until it's redeployed. Validation can't see what is deployed. Recommended: **deploying a home host that is reached prints which routers to redeploy**, from `reached_from`. `deploy-network -e network=home` prints them once at the end.

7. **Show it on home's diagram too?** Recommended: **yes**, as an incoming edge from `agent-developer.router` to `gitea` with the ports, so reading home's diagram alone shows what reaches it. The diagram filter already has a `router_ref` node kind for routers on home.

## 4. Phases

1. **Validation and inventory.** `check_reach` and the `run()` checks, `upstream_rules` and `reached_from`, the warnings. Tests. `validate-network.yaml` passes on every current file, which have no qualified targets.
2. **Router.** Vars, `configuration.nix`, DNS records, the deploy's rule check. Build `configuration.nix` in the `nixos-lab` container for: no rules (the output must be the same as today), LAN and DMZ rules together, and the test network as Ansible renders it. NixOS checks the ruleset with `nft -c` during the build.
3. **Checks and diagrams.** `reachable_targets`, `blocked_targets`, the diagram edges, `host_client_networks`, the redeploy reminder.
4. **Docs.** READMEs and an ARCHITECTURE decision.
5. **Live, on the test network.** Copy [examples/test.yaml](../../networks/examples/test.yaml). Give `test-web` a `reach:` to `home.nats` on 4222, deploy, and check: `test-web` gets to `nats:4222`; `test-web` times out on `nats:22`; `test-proxy` (no rule) times out on `nats:4222`; the router's `forward-allow` shows the rule before the drop. Remove the entry, redeploy the router, and check `nats:4222` times out again.

## 5. Out of scope

- **Home → isolated.** Already covered by `expose:`.
- **Isolated → isolated.** Two lab networks talking would need a decision about trust between them; this plan refuses it.
- **Keeping the source address.** Masquerading hides which lab host connected. Routing lab subnets on the home router instead would need changes outside this project.
- **UDP checks.** Validation accepts `proto: udp`, as for DMZ rules, but the network checks only probe TCP.

## 6. First use: gitea on home

This feature is what makes the move possible. The move itself is a separate change, following [MOVING-HOSTS.md](../MOVING-HOSTS.md), and needs a few more things:

- **gitea_runner:** `settings.gitea` today names a gitea host on the same network, and the runner deploy reads that host's admin login from `secrets/<network>/<gitea>.env` or the network's OpenBao. It would need to accept `home.gitea`, read `secrets/home/gitea.env` (home keeps its secrets in files), and register using the name from decision 3. Validation would require a matching `reach:` entry on the runner.
- **The `git` proxy route:** it goes away. Home has no proxy host, and `external: true` is for isolated networks. Gitea would be reached on home directly, or through a proxy host added to home.
- **Monitoring:** agent-developer's `scrape` job for `git` would need `reach:` on the monitoring host to `home.gitea` port 9100, or home would get its own monitoring.
- **Workstations:** `reach:` entries for 3000 and 22 on `dev-workstation` and any other host that pushes or pulls.
- **Data:** gitea's data disk moves with the VM (MOVING-HOSTS.md case 1 or 2). Its admin login comes from the new network's secrets afterwards (MOVING-HOSTS.md, case 3 note).
