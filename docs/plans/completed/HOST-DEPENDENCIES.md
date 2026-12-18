# Plan: declaring which hosts use which

Nothing in a network file says that one host uses another. Some relationships can be worked out. A `reach:` entry, a proxy route, a runner's `settings.gitea` and a network's `security.pki` all name a host, and the router, proxy and postgres defaults follow from a host's type and network. The rest are only visible as text, or not at all. A webserver whose application settings hold `DATABASE_HOST=10.1.0.12`, a monitoring scrape target, and a postgres `allowed_networks` subnet each point at another host, but nothing ties them to it. A move, a destroy or a change of address breaks them without warning.

This plan adds three things:

- **`uses:`** on a host, declaring the hosts it depends on;
- **one relationship graph** combining declared, named and implied relationships, for everything else to read;
- **detection**, which looks for likely relationships nothing declares and warns about each one. Each warning can be ignored for a host, from the UI or the file.

[MOVE-HOST.md](../MOVE-HOST.md) depends on it. A move uses the graph to find what refers to the host and what needs redeploying afterwards.

## Progress

Done. The decisions in [section 7](#7-decisions) were taken as recommended. Where the build differs from the plan, the progress below says so.

- [x] Phase 1: the graph and deploy order. `host_relations` in [network_config.py](../../../plugins/filter/network_config.py) gives the router, secrets, pki, runner, proxy and monitoring edges. A runner also gets an edge to the proxy its jobs clone through. Only router, secrets, pki and runner edges (and later `uses:`) order deploys: a proxy and its backends, or monitoring and its targets, can go in either order. Tests in `tests/test_host_relations.py`. Deploy order compared on every real network file. One network's order changed: agent-developer's `gitea-runner` now comes right after its `gitea`, not last, because nothing else on that network has to come first. The README's "runners last" now reads "after its gitea, and its proxy".
- [x] Phase 2: `uses:`. Validation (`check_uses`, `check_use_target`), with targets on other networks that no rule can open refused. Unopened uses are worked out on the inventory (`_use_path`, `_use_opening`). Each one goes in its host's `deploy_blocked` and, as a warning, in validation's output. `deploy-host` stops on its host's, and `deploy-network` stops on any of its network's before pruning. Each `uses:` entry in the inventory carries `opened`. Diagrams draw `uses` edges (Mermaid `==>`, labelled "not opened" when nothing opens them) to the hosts drawn on that network's diagram, and list them under Dependencies. Host nodes carry `deploy_blocked`. `destroy-host` lists the hosts that use the one it deletes. Postgres's default client networks get each home host on another network that uses it. The web UI only knows the new edge kind so far (phase 4). Tests in `tests/test_uses.py`; the `uses` row and a Dependencies section in [networks/README.md](../../../networks/README.md).
- [x] Phase 3: detection. `host_relations_suggested` finds addresses and full names in settings and application settings, bare names only as `name:port` or `scheme://name` (section 3). It also finds clients listed by address in `allowed_networks` and `admin_sources`, and `reach:` entries without a `uses:`. A pair joined by any edge, either way round, isn't suggested. Evidence is grouped per pair. `uses_ignore` (entries, or `all`) is validated, and so is a host both used and ignored. Findings that aren't ignored, and stale ignores, are warnings. The inventory carries each host's `reach`, `uses_ignore` and `uses_ignore_all`. On the real network files it finds six relationships, all real: `dev-workstation` and `tpp-collector` use postgres, garage and monitoring through addresses in `settings.environment`. Nothing else, so no tuning was needed. Tests in `tests/test_uses.py` (`Detection`).
- [x] Phase 4: the UI. The diagram response carries `relations` and `suggestions` for the network's hosts. The host panel has Uses, Used by and Suggested (`ui/web/src/diagram/Uses.tsx`): Remove for declared uses, **Add the reach: entry** for an unopened use whose rule goes on the host, Declare and Ignore… for suggestions, and Stop ignoring. **Add use…** offers the `reach:` its router needs and warns when the target needs an `expose:` on its own network. Adding a use by drag is a palette item, **Dependency**, dropped on the host that uses another. Dragging one host onto another would clash with dragging hosts to rearrange the layout. Blocked hosts get a **won't deploy** badge, a notice in the panel, and disabled Deploy buttons (panel, menu, hosts table), and **Deploy network** is disabled with a notice. `uses` edges are dash-dot (`--edge-uses`), with a **Uses** toggle and a legend entry. The topology header counts open suggestions. The destroy dialog lists the hosts that use the host. Checked with typecheck and build, a server test of the panel's edits through the preview (`tests/test_ui_server.py`), and headless screenshots of a signed-in copy of the fixtures, in light and dark at 1500px and 860px wide. Not checked: clicking through the dialogs in a browser.
- [x] Phase 5: docs and backfill. [networks/README.md](../../../networks/README.md) (the `uses` and `uses_ignore` rows, a Dependencies section, the derived and validation lists), [ui/README.md](../../../ui/README.md) (Dependencies), [roles/gitea_runner/README.md](../../../roles/gitea_runner/README.md) (deploy order) and decision 22 in [ARCHITECTURE.md](../../ARCHITECTURE.md). The backfill is by hand (decision 6): on the real network files, validation suggests six relationships in agent-developer, `dev-workstation` and `tpp-collector` using postgres, garage and monitoring. Each was declared or ignored from the host panel's Suggested list, on the UI machine, which tested the UI end to end.

## 1. Target

```yaml
# networks/lab.yaml
hosts:
  - name: web
    type: webserver
    ip: 10.1.0.10
    uses:
      - host: postgres            # a host on this network
        port: 5432                # optional: the target type's service port
        why: app database         # optional, shown on the diagram and in warnings
      - host: nats
      - host: home.gitea          # <network>.<host>, as in reach:
        port: 443
    uses_ignore:                  # detected relationships that aren't real
      - host: monitoring
        why: only a link in the page footer
```

`uses:` and `reach:` each do one job (decision 1):

| | Says | Does |
|---|---|---|
| `uses:` | *web stops working without postgres* | Records the dependency in the graph. It opens nothing. |
| `reach:` | *the router lets web through to postgres on 5432* | Makes a firewall rule, exactly as now. It isn't part of the dependency graph. |

A use across a boundary a router enforces therefore needs both entries. A host on an isolated network that uses home's gitea writes:

```yaml
# networks/agent-developer.yaml (upstream: home)
  - name: gitea-runner
    uses:
      - {host: home.gitea, port: 443, why: registers and fetches jobs}
    reach:
      - {host: home.gitea, port: 443}
```

If the `reach:` is missing, the use is **unopened**: the router would drop it. The editor shows that as a warning, so the file can still be saved. A deploy of the host stops before changing anything (section 4). If a `reach:` exists with no matching `uses:`, the port is open for nothing declared. Detection reports that as a finding, which can be ignored like the others (section 3).

## 2. The relationship graph

There is one function, `host_relations(inventory)` in [network_config.py](../../../plugins/filter/network_config.py). It returns every edge as `{from, to, port, proto, source, why, where}`:

| `source` | Comes from | Declared? |
|---|---|---|
| `uses` | a host's `uses:` | yes |
| `proxy` | the proxy → each `proxy:` route's host and port | named |
| `runner` | a runner → its gitea (`settings.gitea`, or the only one) | named |
| `pki` | each host → the OpenBao its network's `security.pki` names | named |
| `secrets` | each host → its network's OpenBao (`network_secrets_store`) | implied |
| `router` | each host → its network's router (gateway, DNS) | implied |
| `monitoring` | the monitoring host → each target in `settings.scrape` that resolves to a host | named, by address |

Named and implied edges never need a `uses:` entry. Declaring one anyway is allowed and adds its `why`. Those edges come from settings that make the connection work as well as describe it: the proxy serves its routes, and the runner registers with its gitea. A `reach:` only opens a port, so it isn't an edge. Each `uses:` edge records whether a rule opens it, and which: `reach`, `expose`, or `none needed`.

What reads it:

- **Validation:** `uses:` targets exist, and crossings are opened (section 4).
- **Diagrams:** `uses` edges, drawn as a new `uses` kind and dashed, with the port and `why` ([network_diagram.py](../../../plugins/filter/network_diagram.py)). Named edges keep their own kinds.
- **Destroy:** `destroy-host` and the UI's dialog list the hosts that use the one being destroyed. They warn and don't refuse.
- **Deploy order:** `network_config_deploy_order` orders hosts by the graph within a network. The router comes first and OpenBao second, as now, then a host's dependencies before the host. Ties keep file order, and a cycle falls back to file order. Built without a warning for cycles: two hosts that use each other are ordinary (a service and its monitoring), and a warning would nag about them. The hard-coded "runners last" becomes the `runner` edge.
- **Moving and changing an address:** [MOVE-HOST.md](../MOVE-HOST.md) 3.1 and its follow-ups. A host whose `ip` changes in the editor lists who uses it.
- **Postgres:** a `uses:` from another network to a postgres host adds that network to its default client networks, as `reach:` does now (decision 4).

## 3. Detection

`host_relations_suggested(inventory, app_settings)` looks for relationships that **no edge in the graph covers**. Each one it finds is a finding `{from, to, evidence, where, key}`.

It looks in these places:

| Where | Looks for |
|---|---|
| Application settings (`app-settings/<net>/<host>.yaml`) | Another host's address, `<name>.<domain>`, aliases or proxy names (a proxy name counts for the route's backend), in any value. Its bare name only where a host goes, as `name:port` or `scheme://name`, and only for hosts on the same network: as a whole value it is too often a word, such as gitea's `DB_TYPE: postgres`. The port too, when one is next to it (`host:port`, a URL). Routers aren't targets: every host uses its router already. |
| `settings` of any type | The same, in string values: monitoring `scrape` targets, gitea `public_host`, and any future setting. |
| postgres `allowed_networks`, openbao `admin_sources` | An address, or a subnet that holds exactly one host: that host uses this one. A network name, or a subnet holding several hosts, isn't a finding. It says who may connect, not who does, and every host on that network would be flagged. |
| `reach:` entries | A `reach:` with no `uses:` for the same host. The port is open, but nothing says why. **Declare** fills in host and port from the entry. |

These don't count as evidence: a host's own address or names, the gateway, DNS servers, and anything matching only part of a longer token (so `10.1.0.1` isn't found inside `10.1.0.12`).

The **key** is `<from>-><to>`. It is what `uses_ignore` matches, so one ignore covers all evidence between the pair, and new evidence for an ignored pair stays quiet.

**Findings are warnings, never errors.** Validation lists each one as:

> host web (network lab): app-settings/lab/web.yaml has `DATABASE_HOST: 10.1.0.12`, which is postgres's address, but web doesn't declare `uses: postgres`. Declare it, or add it to `uses_ignore`.

An ignore entry whose pair no longer has any evidence is reported once as stale. Deleting it is left to you.

Live detection, from the connections each VM actually makes (conntrack on the routers, `ss` on the hosts), would catch what the files can't see. It's out of scope here, and noted as a later step (section 8).

## 4. Validation

Checks have three levels:

- **error:** the files can't be saved, and nothing deploys. This is what validation does today.
- **deploy:** a new level. The editor shows it as a warning and the file saves. A deploy of the affected host stops before changing anything, and so does `deploy-network` on its network. Deploys of other hosts and networks aren't affected. `validate-network.yaml` lists it among the warnings, marked *blocks deploying <host>*.
- **warning:** shown, and blocks nothing.

The deploy level exists for states that are fine to commit on the way to a fix, but wrong to put live. The unopened use is the first one. Fixing it is a file change (add the `reach:`), so the deploy is never blocked by something only a deploy could fix. `deploy-network` deploys the router first, so the new rule is in place before the host that needs it.

| Check | Level |
|---|---|
| `uses.host` is a host on this network, or `<network>.<host>` on another one | error |
| `uses.host` isn't the host itself | error |
| `port`, if given, is 1–65535; `proto` is `tcp` or `udp` | error |
| The same `host`/`port` pair appears twice | error |
| **Unopened:** a use that a router drops, with no rule to open it. That is DMZ → LAN on the same network, or an isolated network's host → any other network's host, without a `reach:` for that host and port (proto too). | deploy. The UI offers the `reach:`. |
| **Unopened:** a use of an isolated network's host from its upstream (`home` → `lab.web`), without an `expose:` entry on `lab.web` for that port. That is the only way in, and the edge then records the router's WAN address. | deploy. The UI offers the `expose:`. |
| A use between hosts on home networks, or from the LAN to the DMZ of its own network | nothing: they reach each other already |
| A use of another network that no rule can open (sibling isolated networks, or a host's upstream's upstream) | error, worded like `reach:`'s |
| `port` isn't one the target is known to listen on (its type's `ports.yml`, `proxy:`, `expose:`) | warning, as for `reach:` |
| `uses_ignore.host` names a host that exists | error |
| The same pair in both `uses` and `uses_ignore` | error |
| A finding from section 3 | warning |
| A `uses_ignore` entry with no evidence left | warning |

## 5. Web UI

- **Host panel, "Uses" section:** the declared, named and implied edges, both ways (*uses* and *used by*), each with its source and port. The ones that are declared can be edited.
- **Adding a use:** the palette's **Dependency**, dropped on the host that uses another, or **Add use…** in the panel. Built as a palette item: dragging one host onto another would clash with dragging hosts to rearrange the layout. Both suggest the target's port. A use that a router would drop offers its `reach:` (or `expose:`) in the same draft, ticked by default.
- **Unopened uses:** the host carries a warning badge on the diagram. Its **Deploy** button, and **Deploy network**, say that the deploy will stop and why, with the button to add the missing rule. The review before a save lists unopened uses with the other warnings.
- **Suggestions:** detection's findings for the host, each showing its evidence (file, key, value) with two buttons:
  - **Declare** adds the `uses:` entry, filling in the port from the evidence.
  - **Ignore** adds a `uses_ignore` entry and asks for an optional reason.
  
  Both go into the draft and are saved and committed like any other edit. The network page's header counts open suggestions across the network.
- **Diagram:** `uses` edges drawn dashed, with a toggle to hide them. Hovering a host highlights them along with its other links.
- **Destroy dialog:** "Used by: …" above the typed name.
- **Ignored ones** are listed under the suggestions, collapsed, and can be un-ignored.

Viewers see all of this and change nothing.

## 6. What changes, by file

| Area | Change |
|---|---|
| Schema ([networks/README.md](../../../networks/README.md), `HOST_KEYS` in [network_config.py](../../../plugins/filter/network_config.py)) | `uses`, `uses_ignore` |
| [network_config.py](../../../plugins/filter/network_config.py) | `host_relations`, `host_relations_suggested`, the checks in section 4 with the new deploy level (worked out on the inventory, carried per host as `deploy_blocked`, and added to validation's warnings), and deploy order from the graph |
| [deploy-host.yaml](../../../playbooks/deploy-host.yaml), [deploy-network.yaml](../../../playbooks/deploy-network.yaml) | Stop before any change when a host being deployed has `deploy_blocked` messages, listing them. `validate-network.yaml` shows them. |
| [network_diagram.py](../../../plugins/filter/network_diagram.py) | `uses` edges, and `uses`/`used_by` on host nodes for the UI |
| [destroy-host.yaml](../../../playbooks/destroy-host.yaml) | Lists the hosts that use it |
| [ui/server/networks.py](../../../ui/server/networks.py) | The relations and findings in the network model |
| [ui/web/src/diagram/](../../../ui/web/src/diagram/) | The panel section, drag to add, suggestions, edges, destroy dialog |
| Postgres client networks (`host_client_networks`) | `uses:` from other networks (decision 4) |
| Docs | [networks/README.md](../../../networks/README.md), [ui/README.md](../../../ui/README.md), a decision in [ARCHITECTURE.md](../../ARCHITECTURE.md) |

## 7. Decisions

1. **`uses:` and `reach:`.** *Decided: separate.* `reach:` makes firewall rules and nothing else, and `uses:` records dependencies and opens nothing. A use the router would drop is unopened: a warning in the editor, and a stop at deploy (section 4). `uses:` can't widen access by accident, existing files mean what they meant before, and a `reach:` with no declared use is visible as a finding. The cost is two entries for each crossing, which the UI writes together.
2. **Where ignores live.** *Decided: `uses_ignore` in the network file.* It's shared, versioned and reviewed, and validation from a terminal sees it too. Keeping ignores in the UI's own state would make the CLI and UI disagree.
3. **Ignore by pair or by host.** *Decided: by pair (`<from>-><to>`).* An entry for a whole host (`uses_ignore: all`) is allowed for hosts whose settings are mostly addresses that don't matter, such as a workstation's. It is shown as such in the panel.
4. **Postgres client networks from `uses:`.** *Decided: yes*, but only for uses that cross networks, and only when `allowed_networks` is unset. It's what an operator would otherwise add by hand.
5. **Deploy order from the graph.** *Decided: yes, within a network only.* `deploy-network` deploys one network at a time, and cross-network order stays manual.
6. **Backfill.** *Decided: no automatic rewrite.* Once detection ships, run validation on every network and declare or ignore each finding by hand, through the UI. That way each one is looked at.

## 8. Phases

- [x] **Phase 1: the graph.** `host_relations` from named and implied sources only, without schema changes. Deploy order uses it, with the order of existing networks unchanged; the test checks this.
- [x] **Phase 2: `uses:`.** Schema, validation (section 4 without findings), the deploy level and the stop in `deploy-host` and `deploy-network`, the graph, diagrams, the destroy listing, postgres client networks.
- [x] **Phase 3: detection.** `host_relations_suggested`, `uses_ignore`, the warnings and stale ignores. Run it against `tests/fixtures/networks/` and the real networks, then tune out noise before shipping.
- [x] **Phase 4: the UI.** The panel section, drag to add, suggestions with Declare and Ignore, edges, the destroy dialog, the header count.
- [x] **Phase 5: backfill and docs.** Declare or ignore every finding on the real networks (decision 6). Docs.
- [ ] **Later, not in this plan:** live detection from observed connections.

## 9. Tests

- **The graph:** each source in section 2, including cross-network edges, and no duplicate edges.
- **Validation:** each row of section 4.
- **Cross-network uses:** `home.<host>` from an isolated network with and without its `reach:` (a `reach:` for another port or proto doesn't count), a `reach:` with no `uses:` reported as a finding and not as an edge, home-to-home with no warning, upstream to an isolated host with and without `expose:`, and sibling networks refused.
- **The deploy level:** an unopened use saves (the UI's `validate` is valid, with the warning), `deploy-host` of that host stops before `proxmox_vm` runs, `deploy-network` of its network stops before the router, and deploys of other hosts and networks go on.
- **Detection:** each kind of evidence, no partial matches, own and gateway addresses skipped, findings covered by an existing edge skipped, ignores by pair and by host, and stale ignores.
- **Deploy order:** the order of existing fixtures unchanged, dependencies first, and a cycle falling back to file order.
- **The UI**, in the headless harness: the panel, Declare and Ignore going into the draft, and dashed edges.
