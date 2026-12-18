# Plan: reaching upstream hosts from an isolated network

An isolated network's router drops every connection from its LAN and DMZ to private networks (`settings.blocked_networks`), the home LAN included. That's on purpose: [ARCHITECTURE.md §8](../../ARCHITECTURE.md#8-security-requirements) keeps lab hosts away from the home LAN. The drop is all-or-nothing, though. A service that would be better on home, such as gitea, can't be used from an isolated network without unblocking the whole home subnet. Narrowing `blocked_networks` by hand to leave out one address opens every port on that host and needs a long list of subnets that nobody checks.

This plan lets an isolated network's host reach one **upstream host on one port** through the router. It uses the same `reach:` setting that DMZ hosts already use for the LAN. The target is written as a host ID, `<upstream>.<host>`, so validation can check that it is a real host on the network's own `upstream`, and nothing else.

The first use is letting agent-developer's `gitea-runner` and workstations use the gitea already running on home, so the repositories can move there and agent-developer's own `gitea` can be retired ([section 6](#6-first-use-agent-developer-on-homes-gitea)). The feature doesn't depend on that move.

## Progress

Implemented, taking the recommended option of each decision in section 3.

- [x] Phase 1: validation and inventory
- [x] Phase 2: router. `configuration.nix` built in the `nixos-lab` container for no rules (forward chain unchanged), DMZ and LAN sources with DMZ rules and a VPN, and the test network with `test-web` → `home.nats` 4222. `nft -c` passes; the upstream rules sit after the DMZ rules and before the drops.
- [x] Phase 3: checks and diagrams
- [x] Phase 4: web UI. Typecheck and build pass. Checked in a headless harness with the repo's networks plus the test network (`test-web` → `home.nats` 4222): the upstream host node and edges on both diagrams, the dialog's host list (no OpenBao), home's hosts refused, the drop's `reach:` change, and the click to `#/networks/home/host/nats`. Not done: the dialog's hint of known ports (validation's warning covers it), and a save through the running server.
- [x] Phase 5: docs (networks/README.md, roles/router/README.md, ui/README.md, ARCHITECTURE.md decision 20)
- [x] Phase 6: live, on the test network (2026-12-15), deployed from the workstation with `test-web` reaching `home.nats` on 4222. The deploy's checks passed, and by hand: `test-web` → `nats:4222` open, `test-web` → `nats:22` timed out, `test-proxy` → `nats:4222` and `:22` timed out; `forward-allow` had the rule just before the LAN drop. With the entry removed and the router redeployed, `test-web` → `nats:4222` timed out and no upstream rule was left.

Done, including [section 6](#6-first-use-agent-developer-on-homes-gitea).

## 1. Target

```yaml
# networks/agent-developer.yaml (upstream: home)
hosts:
  - name: gitea-runner
    type: gitea_runner
    ip: 10.3.1.9
    reach:
      - host: home.gitea        # <upstream>.<host>: a host in networks/home.yaml
        port: 443               # HTTPS; the runner only talks HTTPS to gitea

  - name: dev-workstation
    type: workstation
    ip: 10.3.1.3
    reach:
      - {host: home.gitea, port: 443}
      - {host: home.gitea, port: 22}   # git over SSH
```

`home.gitea` (192.168.1.4, alias `git`) serves HTTPS with its own certificate from home's OpenBao, because home's `security.pki` is OpenBao and it has no proxy route (`gitea_serves_https`). Its `ROOT_URL` is `https://192.168.1.4/`. Ports 443 and 80 are redirected to `http_port` 3000 by iptables **on the gitea host**, so the router sees, and the rule names, port 443. Its certificate covers `gitea.home.arpa`, `git.home.arpa` and 192.168.1.4. Agent-developer's `security.pki` is the same `home.openbao` root, so its hosts already trust it.

| From → to | Before | After |
|---|---|---|
| `agent-developer.gitea-runner` → `home.gitea` tcp/443 | dropped | allowed |
| `agent-developer.dev-workstation` → `home.gitea` tcp/443, tcp/22 | dropped | allowed |
| either host → `home.gitea` other ports | dropped | dropped |
| any other `agent-developer` host → `home.gitea` | dropped | dropped |
| any `agent-developer` host → rest of home, other networks, Proxmox | dropped | dropped |
| home → `agent-developer` | `expose:` only | `expose:` only (unchanged) |

The router masquerades the connection, as it does for internet traffic, so `home.gitea` sees it as coming from the router's `wan_ip` (192.168.1.31), not from 10.3.1.9. Gitea's logs and rate limits therefore see one address for the whole network.

## 2. What exists and what has to change

| Area | Today | Change |
|---|---|---|
| Schema ([networks/README.md](../../../networks/README.md)) | `reach:` only on `zone: dmz` hosts; `host` is a LAN host of the same network | `host` can also be `<upstream>.<host>`, on any non-router host of an isolated network, in either zone. A bare name keeps today's meaning and rule (DMZ only). |
| Validation ([network_config.py](../../../plugins/filter/network_config.py) `check_reach`, the `pending_reach` loop in `run()`) | Rejects `reach` outside the DMZ; target must be a LAN host of the network | Split on the target's form. A qualified target must name the network's `upstream`, an existing non-router host there, not an `openbao` host (decision 4). Port and proto are checked as now. A warning when the port isn't one the target is known to listen on (decision 5). Error on `reach` with a qualified target on a home network: home hosts reach each other already. |
| Inventory (`network_config_inventory`) | `network.dmz_rules` from `_dmz_rules` | Add `network.upstream_rules`: `{name, src_host, src_ip, src_zone, dst_host (the ID), dst_ip, proto, port}`, without duplicates, sorted like `dmz_rules`. Home hosts that are reached get a list of who reaches them (`reached_from`, the routers' `wan_ip`s), for postgres and the reminder in decision 6. |
| Router vars ([router-vars.nix.j2](../../../roles/router/templates/router-vars.nix.j2), [defaults](../../../roles/router/defaults/main.yml)) | `blockedNetworks`, `dmzRules` | `upstreamRules = [ { name; srcAddress; iface; dstAddress; proto; port; } ]` from `router_upstream_rules` |
| Router NixOS ([configuration.nix](../../../roles/router/files/configuration.nix)) | `extraForwardRules` (`mkBefore`): DMZ rules, `LAN → DMZ`, then the private-network drops | Each upstream rule as `iifname "<ens19 or ens20>" oifname "ens18" ip saddr S ip daddr D <proto> dport P accept comment "upstream: <name>"`, placed **before** the drops. Nothing else changes: NAT already masquerades on `ens18`, and replies are accepted by the established rule. |
| Router DNS (dnsmasq) | Records for the network's own hosts | Records for each reached upstream host, as `<host>.<upstream domain>` (decision 3). Only reached hosts, so the router doesn't publish home's inventory. |
| Router deploy ([configure.yml](../../../roles/router/tasks/configure.yml)) | Checks each DMZ rule's comment is in `forward-allow` | The same check for each upstream rule. |
| Postgres client networks (`host_client_networks`) | Own network, VPN, upstream when exposed, DMZ sources | A home host also gets each router in its `reached_from` as a `/32`, because that is the source address it sees. |
| Network checks ([network_verify](../../../roles/network_verify/), `reachable_targets`, `blocked_targets`) | `reachable_targets` is empty without a DMZ. `blocked_targets` checks home's gateway, Proxmox, other networks' gateways and every other OpenBao. | `reachable_targets`: every TCP upstream rule from this host must get through (a refusal counts, as now). `blocked_targets`: for each reached upstream host, port 22 must time out unless a rule allows it, the same SSH trick the DMZ checks use. Also from a host on the same network **without** a rule, so the rule is shown to be per host. |
| Diagrams ([network_diagram.py](../../../plugins/filter/network_diagram.py)) | DMZ rules as `reach` edges; one `blocked` edge from LAN to upstream | A node for each reached upstream host (new kind `upstream_host`, with `network` and `host`) beside the upstream node, and a `reach tcp 3000` edge to it. The rules table lists them. Home's diagram shows an incoming edge from the router (decision 7), and a reached home host's node carries `reached_from` (network names) for the web UI's panel and destroy dialog. |
| Teardown | — | Nothing. Rules live in the router's config, so destroying the source host and redeploying the router removes them. |
| Web UI ([ui/web/src/diagram/](../../../ui/web/src/diagram/)) | `reach:` is edited in the YAML tab ([Editor.tsx](../../../ui/web/src/Editor.tsx)), or added with the palette's "DMZ access" item, which only DMZ hosts take and which lists only the network's own LAN hosts | The palette item, drop dialog, diagram and host panel learn qualified targets. See [Web UI](#web-ui) below. |
| Docs | | [networks/README.md](../../../networks/README.md) (`reach`, the DMZ access table, "What is derived"), [roles/router/README.md](../../../roles/router/README.md) (rule order, the `nft` check), a decision in [ARCHITECTURE.md §11](../../ARCHITECTURE.md#11-architectural-decisions). |
| Tests ([tests/](../../../tests/)) | `tests/test_dmz.py` covers `reach:` | New `tests/test_upstream_reach.py`: validation (each refusal below), inventory rules, router vars, client networks, verify targets, diagram edges. Fixtures: add a reached host to `tests/fixtures/networks/home.yaml` and a reach entry to `lab.yaml`. |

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

### Web UI

The server needs no new endpoint: the draft preview and `diagram/preview` already run the full validation and `network_diagram_model`, and the overview (`api.networks()`) already lists every network's hosts. The changes are in [ui/web/src/diagram/](../../../ui/web/src/diagram/), following the [ui-frontend](../../../.claude/skills/ui-frontend/) and [d3-network-diagram](../../../.claude/skills/d3-network-diagram/) skills.

| Where | Change |
|---|---|
| Palette ([Palette.tsx](../../../ui/web/src/diagram/Palette.tsx) `SERVICES`, [drop.ts](../../../ui/web/src/diagram/drop.ts) `PaletteItem`, `itemLabel`) | A new item, **Upstream access** (`{kind: "upstream_reach"}`): "Lets a host connect to one host on the upstream network on one port." Shown only on isolated networks with an `upstream`. "DMZ access" keeps its meaning. |
| Drop targets (`targetsFor`) | For `upstream_reach`: every non-router host, either zone, is `ok`. A router gets "The router can't take reach: entries". On a home network every host gets "Home hosts reach each other already". |
| Drop dialog (`DropDialog`) | "Upstream host" select, filled from the overview's hosts of `network.upstream` minus routers and `openbao` hosts (decision 4), each shown as `name (ip)`. Port and protocol as for DMZ access. A hint under the port lists the ports the target is known to listen on, when the diagram model has them, so decision 5's warning is rarely needed. The overview is loaded once when the dialog opens; if the upstream file has errors, the dialog says so and still lets the user type a name. |
| Draft edit (`changesFor`) | Appends `{host: "<upstream>.<name>", port, proto?}` to the host's `reach:`, the same path DMZ access uses. Validation in the preview is what accepts or refuses it. |
| Diagram model types ([api.ts](../../../ui/web/src/api.ts) `DiagramNode`) | A new node kind for a reached upstream host (`upstream_host`, with `network` and `host` = the ID). Add it to the kind union. |
| Layout ([layout.ts](../../../ui/web/src/diagram/layout.ts)) | The upstream is a single loose node today. Reached upstream hosts go in a row beside it, at the same `y`, centred on it, so `reach` edges run from the LAN/DMZ host up to them past the router. When there are none, the layout is unchanged. Home's diagram: the incoming edge from the `router_ref` node (decision 7) needs no layout change. |
| Graph ([NetworkGraph.tsx](../../../ui/web/src/diagram/NetworkGraph.tsx)) | `upstream_host` nodes open the upstream network's page with that host selected (`opensNetwork`), and are **not** `selectable`: the host panel edits only this network's draft. Drawn with the upstream's style, not a local host's. `flow` edges to them need no new style; their label reads `reach tcp 3000`. |
| Host panel ([HostPanel.tsx](../../../ui/web/src/diagram/HostPanel.tsx) Settings) | The Traffic list shows the upstream rules from and (on home) to the host, as it does for DMZ rules. On a home host that is reached, a line names the routers to redeploy when its `ip` changes (decision 6, from `reached_from`). The footnote's "reach: is edited in the YAML tab" now also points at the palette. |
| Editor ([Editor.tsx](../../../ui/web/src/Editor.tsx)) | Nothing new: changing or removing `home.gitea` in home's file shows the broken `reach:` entries under "Problems this causes in other files" (`other_errors`), as long as validation reports them against the source network. Check that it does in phase 1. |
| Runs ([RunConsole.tsx](../../../ui/web/src/RunConsole.tsx)) | The redeploy reminder from `deploy-network`/`deploy-host` on home is ordinary task output. Nothing new unless it turns out to be lost in the log; then show it as a notice above the console. |
| Destroy ([Destroy.tsx](../../../ui/web/src/Destroy.tsx)) | Destroying a reached home host: the confirm dialog lists the networks whose `reach:` entries name it (the node's `reached_from` in home's diagram model), so the user knows those routers keep a dead rule until redeployed. |

## 3. Decisions

1. **Syntax: extend `reach:` with host IDs, or add a new `upstream_reach:` setting?** Recommended: **extend `reach:`**. It's one idea ("this host may open this port on that host"), the `<network>.<host>` ID is already how hosts are named across networks (`home.openbao` in `security:`), and the bare/qualified split makes the direction obvious. The cost is that `reach:` on a LAN host is allowed only with qualified targets, which the error message has to explain.

2. **Per host, or also network-wide?** Several hosts may need the same target (runner, workstations, monitoring). Recommended: **per host only** for now. Each rule names its source, so the router's rules and the checks stay exact, and the repetition is a few lines. A `network.reach:` for "every LAN host" can be added later if it turns out to be common.

3. **DNS for reached hosts.** The router forwards names outside its domain to public resolvers, so `git.home.arpa` doesn't resolve from agent-developer today. Home hosts are named `<name>.home.arpa` plus `<alias>.home.arpa` for each alias (the host's `names` in the inventory), not `<host>.<upstream domain>`, and their records are on the home router, which this project doesn't manage. Certificates also carry the host's address, so HTTPS to `https://192.168.1.4/` verifies without DNS, and that is gitea's `ROOT_URL` today. Recommended: **add records on the isolated router for each reached host's `names`** → its `ip`, and nothing else from home. Cheap, keeps home's other names private, and lets people use `git.home.arpa` from both networks. It isn't needed for the first use to work.

4. **May an isolated network reach home's OpenBao?** [NETWORK-SECURITY.md](NETWORK-SECURITY.md) (4.4) and `blocked_targets` say an isolated network has no business with another network's OpenBao. Hosts get certificates and CA keys at deploy time, so they never need it. Recommended: **refuse `openbao` targets**, so `reach:` can't undo that decision by accident. If it is ever needed, it should be its own decision.

5. **Check the port against the target?** The diagram code already knows the ports a host is reached on (its type's defaults, `settings`, `proxy:`). Recommended: **warn** when the port isn't one of them, plus 22. A gitea that serves HTTPS itself also listens on 443 and 80 (redirected on the host), so they count as its ports. Not an error, because a role may listen on ports the project doesn't record.

6. **When the upstream host changes.** Rules use addresses, so changing `home.gitea`'s `ip` leaves agent-developer's router with a stale rule until it's redeployed. Validation can't see what is deployed. Recommended: **deploying a home host that is reached prints which routers to redeploy**, from `reached_from`. `deploy-network -e network=home` prints them once at the end.

7. **Show it on home's diagram too?** Recommended: **yes**, as an incoming edge from `agent-developer.router` to `gitea` with the ports, so reading home's diagram alone shows what reaches it. The diagram filter already has a `router_ref` node kind for routers on home.

## 4. Phases

1. **Validation and inventory.** `check_reach` and the `run()` checks, `upstream_rules` and `reached_from`, the warnings. Tests. `validate-network.yaml` passes on every current file, which have no qualified targets.
2. **Router.** Vars, `configuration.nix`, DNS records, the deploy's rule check. Build `configuration.nix` in the `nixos-lab` container for: no rules (the output must be the same as today), LAN and DMZ rules together, and the test network as Ansible renders it. NixOS checks the ruleset with `nft -c` during the build.
3. **Checks and diagrams.** `reachable_targets`, `blocked_targets`, the diagram edges, `host_client_networks`, the redeploy reminder.
4. **Web UI.** The palette item, drop dialog and `changesFor`; the `upstream_host` node kind, its layout and click; the host panel's traffic and reminder; the destroy warning. Build `ui/web` and check it in the headless harness: on the test network, add Upstream access from `test-web` to `home.nats` by drag and by Add…, see the edge in the draft's diagram, save, and check the YAML; check that a router and the home network refuse the item; check that clicking `home.nats` on the diagram opens home's page.
5. **Docs.** READMEs, an ARCHITECTURE decision, and the UI's README if it lists palette items.
6. **Live, on the test network.** Copy [examples/test.yaml](../../../networks/examples/test.yaml). Give `test-web` a `reach:` to `home.nats` on 4222, deploy, and check: `test-web` gets to `nats:4222`; `test-web` times out on `nats:22`; `test-proxy` (no rule) times out on `nats:4222`; the router's `forward-allow` shows the rule before the drop. Remove the entry, redeploy the router, and check `nats:4222` times out again.

## 5. Out of scope

- **Home → isolated.** Already covered by `expose:`.
- **Isolated → isolated.** Two lab networks talking would need a decision about trust between them; this plan refuses it.
- **Keeping the source address.** Masquerading hides which lab host connected. Routing lab subnets on the home router instead would need changes outside this project.
- **UDP checks.** Validation accepts `proto: udp`, as for DMZ rules, but the network checks only probe TCP.

## 6. First use: agent-developer on home's gitea

Home already has a gitea, `home.gitea`. Rather than moving agent-developer's gitea VM ([MOVING-HOSTS.md](../../MOVING-HOSTS.md)), the repositories move to home's gitea by changing their git remote, and the runner **stays on agent-developer**, registered with `home.gitea` through a `reach:` rule. Jobs keep running on the isolated network, away from the home LAN, and only the runner's connection to gitea crosses the router. This is a separate change that comes after phase 6, in this order:

1. **Reach rules.** `reach:` to `home.gitea` on 443 on `gitea-runner`, and on 443 and 22 on `dev-workstation` and any other host that pushes or pulls. This is the [section 1](#1-target) example. Deploy agent-developer's router.
2. **Runner: register with an upstream gitea.** Today [gitea_runner](../../../roles/gitea_runner/defaults/main.yml) picks a gitea on its own network (`gitea_runner_giteas`), and the validator ([network_config.py](../../../plugins/filter/network_config.py), around `settings.gitea`) requires one there. Changes:
   - `settings.gitea` accepts a host ID, `<upstream>.<host>`, which must be a `gitea` host on the network's `upstream` (the same check as a qualified `reach:` target). Validation then requires a `reach:` entry on the runner to that host on the port of its `ROOT_URL` (443 for home's), so the setting can't be made without the firewall rule.
   - `gitea_runner_gitea` looks the host up across networks when the setting is qualified. The admin login is read from home's secrets, `secrets/home/gitea.env` (home keeps them in files), the way [remote.py](../../../ui/server/remote.py) already does for the networks repository. `gitea_runner_gitea_via` is already `localhost` for a gitea not on an isolated network, which is right: the control machine reaches home directly to get the registration token.
   - `gitea_runner_gitea_url` is `https://<ip>:<http_port>/` today, which would need a second rule for 3000. For an upstream gitea it uses gitea's `ROOT_URL` instead (`https://192.168.1.4/`), so one rule on 443 covers registration, polling and clones. The certificate has the address, so no DNS is needed.
   - `gitea_runner_gitea_route` is `{}`: home has no proxy route to gitea.
   - Jobs clone from gitea's `ROOT_URL`. Job containers run on the runner and are masqueraded by Docker, so their connections come from the runner's address and the same rule covers them. Job containers already get the VM's CA bundle mounted (and `NODE_EXTRA_CA_CERTS`), and the VM trusts home's root through agent-developer's PKI, so clones over HTTPS verify. The proxy-CA file (`gitea_runner_proxy_ca`) isn't needed for an upstream gitea. If `public_host` is ever set to `git.home.arpa`, the runner needs decision 3's records.
   - Re-registering: the runner's state (`.runner`) names agent-developer's gitea. The deploy has to see that the URL changed and register again, or the move says to delete the state file first.
3. **Repositories.** For each repository: create it on `home.gitea`, then `git remote set-url origin https://192.168.1.4/<owner>/<repo>.git` (or `git@192.168.1.4:<owner>/<repo>.git`; `git.home.arpa` once decision 3's records exist) and `git push --mirror` from a full clone (a workstation, after step 1). This moves branches and tags only. Issues, pull requests, wiki and releases stay behind unless gitea's own migration is used instead: home's gitea can pull from agent-developer's through the `git` route (`external: true`, so it is on the router's WAN address). Actions secrets and variables are set again by hand.
4. **Workstations and CI.** Point each clone's `origin` at home's gitea. Workflows that name the old address (`git.agent-developer.home.arpa`) are changed.
5. **Retire agent-developer's gitea (done by the owner, by hand; not part of the implementation).** Claude doesn't change, deploy or destroy anything for this step. When nothing uses it, the owner will: remove the `git` proxy route and the monitoring `scrape` job for `git` ([agent-developer.yaml](../../../networks/agent-developer.yaml)), then destroy the `gitea` host and its data disk. Home's gitea is monitored from home, if at all. Agent-developer's monitoring doesn't get a `reach:` to it.

The networks repository is already on `home.gitea` (`gitadmin/networks`, set up by [remote.py](../../../ui/server/remote.py)) and is not affected. `home.gitea` is `core: true`, so destroying home's VMs never removes it. Nothing here changes home's file. Home needs a deploy only to show decision 7's diagram edge.
