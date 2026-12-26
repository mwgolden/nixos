# Plan: moving a host to another network from the web UI

A host can already move to another network without being rebuilt ([MOVING-HOSTS.md](../MOVING-HOSTS.md)). You move its entry to the other network's file with the same `vm_id`, copy its secrets, and run `deploy-host` on the new network. The deploy finds the VM where it was last deployed. It then moves its network card to the new bridge and the VM to its new address, and updates its `net-<network>` tag and its notes. The disks are kept.

The web UI can't do any of this. Its editor saves one network file at a time, so a move becomes two saves with a broken state in between. The secrets are copied by hand. Nothing lists what else refers to the host. Nothing stops a deploy from cloning a new VM when the old one wasn't where the file said.

This plan adds **Move to network…** to the UI. It is backed by a file change made in one commit and by a new playbook, `move-host.yaml`. That playbook only ever moves an existing VM.

**Depends on [HOST-DEPENDENCIES.md](completed/HOST-DEPENDENCIES.md).** A move has to know what refers to the host. Without declared relationships, it would only find the ones a network file names structurally. It would miss a webserver whose application settings hold the moving postgres host's address. This plan reads that plan's relationship graph (`host_relations`) and its detection (`host_relations_suggested`), both now built. Since then, [NEW-ROLES-DEVELOPMENT.md](NEW-ROLES-DEVELOPMENT.md) added edges of its own to that graph: `cluster` and `rolling` (F1, F4) and `service` (F8, `SERVICE_USES`). A move reads them the same way.

## Progress

Done (2026-12-26): every story in [section 9](#9-stories) is built, and the live check passed. Every recommendation in [section 6](#6-decisions) is taken. Its dependency, [HOST-DEPENDENCIES.md](completed/HOST-DEPENDENCIES.md), is done (phase 0 below). The work is split into the stories in [section 9](#9-stories), one commit each.

Checked against the project on 2026-12-26, after the transit gateway and the new host types (k3s, Jupyter, Spark, RabbitMQ, Kafka). Clusters, service contracts, secrets per declared entry and `hand:` keys, transit `reach:` entries and the multi-network lock are now covered below. The check of how `destroy-network` treats a `moved` VM is done (3.4).

## 1. What "not destructive" means

A move never:

- clones, destroys or recreates a VM, or detaches, resizes or reformats a disk;
- deletes a secret, a secrets file, an OpenBao entry or a certificate on the network it leaves;
- removes anything from a network file without listing it in the review before the save;
- changes anything before every check has passed.

A move can always be undone by moving the host back, because the VM and its disks are the same ones. Some things are left behind, such as old secrets, the old certificate and the old diagram entry. They are reported, and they are removed only by hand.

## 2. What exists

| Area | Today | Gap |
|---|---|---|
| Moving the VM ([host_deploy](../../roles/host_deploy/tasks/main.yml), [placement.yml](../../roles/nixos_base/tasks/placement.yml), [switch.yml](../../roles/nixos_base/tasks/switch.yml)) | Finds the VM by `vm_id` at the address in its notes. Moves `net0` and the address, waits on the new address, and records it. An interrupted move is found on either side (`placement_candidates`). | None for the VM itself. The problem is that `deploy-host` *creates* a VM when the `vm_id` doesn't exist, which is the wrong thing for a move. |
| Ownership ([ownership.yml](../../roles/network_config/tasks/ownership.yml)) | A VM tagged for one network and declared in another is reported as `moved` and never pruned. [destroy-network.yaml](../../playbooks/destroy-network.yaml) leaves it alone too ("moved to another network file"). | Nothing; this already makes the state between the commit and the run safe. |
| Locks ([nixlab_lock.py](../../plugins/callback/nixlab_lock.py)) | One network from `-e network`, plus any named in `-e nixlab_lock_also=<network>,…`, all taken together. The transit gateway's `transit_routers` runs use it, and `runs.py` sets it for them. | Nothing in the lock itself. `move-host` has to take `from` through `nixlab_lock_also`. |
| Secrets ([MOVING-HOSTS.md](../MOVING-HOSTS.md#secrets-are-found-by-name), [HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md)) | Found by network and name: `<host>`, and `<host>-users` for the types with declared entries (postgres, RabbitMQ, Kafka, Jupyter). Copied by hand. A cluster's nodes and a service's consumers on the same network read the target's secrets (`host_secrets_readers`). Consumers on another network get `hand:` keys instead (H3, `host_secrets_hand_missing`). | No copy step, and no check that the target network doesn't already hold different values under that name. Nothing says that a move across networks turns a consumer's store login into `hand:` keys, or the reverse. |
| Editor ([app.py](../../ui/server/app.py) `save`, [editor.py](../../ui/server/editor.py)) | One file and its application settings per save, validated against the others on disk, then committed. | Can't save two network files at once, or move `app-settings/<a>/<host>.yaml` to `app-settings/<b>/`. |
| References | Validation reports the ones that break: a `reach:` to the host, a runner's `settings.gitea`, a `<src>.<host>` upstream or transit reach, a cluster's `join:` or `cluster:` (a cluster never spans networks), and a service reference (`connections:`, `ldap.host`, `s3.host`, `registry.host`, `spark.connect`) that names a host which doesn't offer that service. | Nothing proposes the fixes. You find them from the errors one at a time. Relationships that are only an address in some settings aren't found at all. [HOST-DEPENDENCIES.md](completed/HOST-DEPENDENCIES.md) fills this gap. |
| Follow-up deploys | [upstream-reminder.yml](../../playbooks/tasks/upstream-reminder.yml) lists routers that reach the host from another network. `transit_reminders` lists the routers and gateway that hold its transit rules. | Nothing says that the old and new routers need redeploying for DNS, DMZ rules and port forwards, or that proxies need it for their routes. |

## 3. Design

A move has two steps, matching how everything else works here. **The files say where the host should be. A run makes Proxmox match.**

1. **The file change**, made by the UI (or a script) as one commit across both network files.
2. **The run**: `move-host.yaml`, which checks everything, copies the secrets and moves the VM.

Why the playbook doesn't edit the YAML: deploys from the UI read a release, a read-only checkout ([HOME-CORE.md](HOME-CORE.md) 3.4), so a playbook can't write the branch. Files that Ansible rewrote would also lose the comments and layout the editor keeps. And if the playbook committed only after it had moved the VM, a failure partway would leave the files describing the old place while the VM sits in the new one. Committing first leaves a state the project already handles: ownership calls it `moved`, and placement finds the VM on either side.

### 3.1 The file change

One function takes the two network files, the host, the target network, and the new address and zone. It returns the edited texts and a list of every change, each with a reason. The UI's dialog and a terminal script (decision 2) both use it. It edits through `editor.apply`, so comments and layout are kept.

**The host's own entry**, removed from `<src>.yaml` and appended to `<dst>.yaml`:

| Field | Done |
|---|---|
| `name`, `type`, `vm_id`, `cores`, `memory_mb`, `cpu`, `full_clone`, `data_disk`, `settings` | Kept as they are. `vm_id` must stay, because it is what makes this a move. |
| `ip` | Required. The dialog suggests a free address in the target zone's subnet, outside DHCP, the way **New network…** suggests addresses. |
| `zone` | `lan` by default. `dmz` only if the target has a DMZ. |
| `reach` | Bare names (LAN hosts of the old network) are dropped, because they mean nothing on the target. For `<network>.<host>` entries, each is kept if the target can still open it (the same upstream, or the same transit gateway with tables routing both ways), rewritten to a bare name if that host is on the target's LAN (`home.gitea` → `gitea` when moving into home), and dropped otherwise. |
| `expose` | Kept if the target is isolated, dropped if it is home. |
| `proxy` | Kept if the target has a `proxy` host, dropped otherwise. The new names are `<name>.<dst domain>`. |
| `aliases`, `core` | Kept only when moving between home networks. Otherwise dropped. A move is refused for `core: true` hosts anyway (section 5). |
| `settings.gitea` (runners) | Cleared if the gitea it named isn't on the target. Validation then needs the target to have exactly one gitea, or the dialog asks which one. |
| `settings.join`, `settings.cluster` | Never moved: a cluster member is refused (section 5). |
| Service references in its settings (`connections:`, `ldap.host`, `s3.host`, `registry.host`, `kernels[].spark.connect`, from `SERVICE_USES`) | Rewritten like `uses:` below: bare names become `<src>.<name>`, `<dst>.<name>` becomes bare. A reference that now crosses networks loses its store login, so the change lists the `hand:` keys it will need ([HOST-SECRETS-SHARING.md](HOST-SECRETS-SHARING.md) story 3). One that now stays on the network gets its store login back, and its `hand:` keys are listed as no longer used. If the target can't reach the service at all, it is a blocker. |

**Other entries that name the host.** These are the edges into and out of the host in `host_relations` ([HOST-DEPENDENCIES.md](completed/HOST-DEPENDENCIES.md) section 2), so a new kind of relationship is handled there, not here.

| Where | Done |
|---|---|
| `<src>` DMZ hosts with `reach: <host>` | The entry is dropped. |
| `<src>` runners whose `settings.gitea` names it (moving a gitea) | Shown as a blocker: the runners would have no gitea. Move or remove them first, or move them in the same dialog (decision 4). |
| Other networks' `reach: <src>.<host>` | Rewritten to `<dst>.<host>` if they can open it (`<dst>` is their upstream, or both are attached to one transit gateway whose tables route both ways), dropped otherwise. |
| Other hosts' service references to it (`connections:`, `ldap.host` and the rest) | Rewritten to name it where it now is, as for `uses:`. The ones whose login changes between the store and `hand:` keys are listed with the keys. A consumer on `<src>` that can't reach it on `<dst>` is a blocker that names the consumer. |
| `app-settings/<src>/<host>.yaml` | Moved to `app-settings/<dst>/<host>.yaml` in the same commit. |
| `<src>.layout.json` | The host's position is dropped. It is placed automatically on the target. |
| `uses:` from hosts on `<src>` to it | Rewritten to `<dst>.<host>`. If a router now drops the use, the dialog offers the `reach:` (or `expose:`) that opens it, ticked by default, in the same commit. Left unticked, the use is unopened and blocks deploying *that* host ([HOST-DEPENDENCIES.md](completed/HOST-DEPENDENCIES.md) section 4), not the move. If no rule can open it (sibling isolated networks), the move is blocked and the dialog names the host. |
| Its own `uses:` | Bare names (hosts on `<src>`) become `<src>.<name>`, and `<dst>.<name>` becomes a bare name. Its own `reach:` entries are rewritten to match, and missing ones are offered the same way. An unopened use of its own would stop the `move-host` run, so the dialog won't save one: tick the rule, or remove the use. |
| `uses_ignore` entries naming it, and its own | Rewritten the same way as `uses:`. |
| Detected relationships ([HOST-DEPENDENCIES.md](completed/HOST-DEPENDENCIES.md) section 3) that aren't ignored | Not changed. They are listed as "may refer to it, check by hand", each with its evidence. Saving with any listed asks for confirmation. |

Each dropped or rewritten entry appears in the dialog and the review with its reason, and nothing is changed silently. The result is validated **as a whole**, with every network file and the application settings together, before it can be saved. The commit message is `Move <host> from <src> to <dst>`, followed by one line per other change.

### 3.2 `move-host.yaml`

```bash
ansible-playbook playbooks/move-host.yaml -e from=lab -e network=home -e host=runner
```

`network` and `host` name the host's entry in the file it is now in, as for `deploy-host`. `from` is where the VM is, and the run asserts it matches the VM's `net-<network>` tag. Requiring it up front means both networks can be locked before anything is read (decision 3). The lock is the existing `nixlab_lock_also`: the UI's run sets it to `from` in `runs.py`, as it does for `transit_routers`, and the playbook stops at once if `nixlab_lock_also` doesn't name `from`, so a terminal run without it can't take only one lock.

| Step | What happens | Changes anything |
|---|---|---|
| 0. Lock | Both networks (`network`, and `from` through `nixlab_lock_also`), and the template lock shared. | no |
| 1. Load | The files, and the host's entry in `network`. The VM's Proxmox config, tags and notes by `vm_id`. | no |
| 2. Check it is a move | The VM **exists**, has the entry's name and is tagged `net-<from>`. If it is tagged `net-<network>`, the move already happened (or was interrupted) and the run carries on as a redeploy. If it doesn't exist, the run stops: *"VM N doesn't exist; this isn't a move. Deploy it with deploy-host."* | no |
| 3. Preflight | The host has no deploy-level problems, such as unopened uses ([HOST-DEPENDENCIES.md](completed/HOST-DEPENDENCIES.md) section 4). The VM answers where placement looks. The target's router is up if it is isolated. No other VM tagged `net-<network>` has this name ([case 3](../MOVING-HOSTS.md#moving-onto-a-name-that-is-already-taken)). The source secrets can be read, `<host>` and `<host>-users` if it has them, and the target store has either none under those names or the same values. Its `hand:` keys for services that are now on another network are filled in on the target (`host_secrets_hand_missing`). The target's signer answers if the target uses `security.pki`. Each failure names its fix. | no |
| 4. Copy secrets | `<host>` and `<host>-users` from the source (OpenBao or `secrets/<from>/<host>.env`, `<host>-users.env`) to the target, the same way a deploy imports a `.env` file. The source is kept. | target secrets only |
| 5. Move | `host_deploy` as `deploy-host` runs it: prepare, `proxmox_vm` (tags), placement, identity, configure and switch, verify. | the VM |
| 6. Diagrams | Both networks' diagrams, as `deploy-host` already draws them. | diagrams |
| 7. Follow-ups | Lists what to redeploy and why, from the host's edges in `host_relations`: `<from>`'s router (DNS record, DMZ rules, port forwards), `<network>`'s router (the same), proxies on either side whose routes changed, routers that reach it from other networks (`upstream-reminder.yml`), routers and the gateway that hold its transit rules (`transit_reminders`), routers on networks that reach a proxy whose route names changed (F7), hosts that read its secrets or use its services (`host_secrets_readers`, F8's "changes travel by relation"), hosts that `uses:` it (their settings may hold its old address), and, on home, the DNS records to change on the home router. They are run only with `-e follow_ups=true` (decision 5). | only with the flag |

Re-running is safe at any point. After step 4 the target secrets match, so step 3 passes. After step 5 the VM is tagged for `network`, and step 2 treats the run as a redeploy.

Moving back is the same run in the other direction, after the file change in reverse. The old secrets are still there, and step 3 checks they are the same as the ones the host now has.

### 3.3 `deploy-host` on a moved host

Today a move is just `deploy-host` on the new network, and that stays possible. `deploy-host` gains the step 2 check as a warning: when the VM is tagged for another network, it says that this is a move, names `move-host.yaml`, and goes on. Decision 6 is whether it should stop instead.

### 3.4 Between the commit and the run

The files say the host is on `<dst>`, while the VM is still on `<src>`. During that window:

- Ownership reports it as `moved` on `<src>`, which is never pruned. `destroy-network <src>` leaves it alone, because it is declared elsewhere (checked 2026-12-26: [destroy-network.yaml](../../playbooks/destroy-network.yaml) lists it under "moved to another network file").
- A deploy of `<src>`'s router drops the host's DNS record and DMZ rules. That is what the files say, but the host is still running there. The UI's deploy dialog warns about this while a move is pending.
- The UI shows the host on `<dst>` marked **move pending** (the VM's tag is still `net-<src>`), with **Move now**. On `<src>`, a ghost node links across to it.

## 4. Web UI

**Starting a move.** The host panel gets **Move to network…** for operators. The dialog asks for:

- the target network (any other network, with refused ones greyed out and the reason shown on hover);
- the zone, and the address, pre-filled with a free one;
- the gitea, for a runner, when the target has more than one.

It then lists the changes from 3.1 in three groups: *kept*, *changed*, *dropped*, plus blockers. It also lists what the run will do with secrets, and which follow-up deploys there will be.

**Saving.** **Review and save…** shows both network files' diffs, the moved application settings file and the commit message. A new endpoint, `POST /api/networks/{src}/move`, takes the base hashes of both files and of the application settings file. It refuses the save if either network is busy or either file changed on disk. It validates everything together, writes both files and moves the settings file, then makes one commit and pushes it. The editor's single-file save is left as it is.

**Moving.** Once saved, **Move now** starts `move-host`. When deploys use releases, this follows the same chain as **Review and save…**'s deploy: save, make a release, select it, run. The run console shows the preflight results first. The follow-ups become buttons, each a `deploy-host` run.

**Without a VM.** If the host was never deployed (no VM with its `vm_id`), the dialog says so. The save is then just a file change, with no **Move now**.

**Roles.** Operators can start a move and its runs. A move doesn't destroy anything, so it doesn't need **Allow destroy** or a fresh code. Showing the secrets it copies would need admin, but the copy itself never shows them.

## 5. Moves refused

| Host | Why |
|---|---|
| `router` | It *is* the network's way out. Moving it means rebuilding the network. |
| `openbao` | The network's secrets, PKI and SSH CAs are keyed to it, and other networks pin its identity. |
| `core: true` | The home core is set up and migrated deliberately ([HOME-CORE.md](HOME-CORE.md) 6.4). |
| `proxy` | Decision 7. It is possible, but every route on both networks changes. |
| any | While either network is busy, or the files don't validate as they are. |
| a gitea with runners on its network | Unless the runners move too (decision 4). |
| a cluster's node: a first node with others, a node with `join:`, a member with `cluster:` (k3s, Spark, RabbitMQ, Kafka) | A cluster never spans networks (F1), and a node moved alone would leave its cluster. Moving a whole cluster is decision 4. A first node with no others is an ordinary host. |
| `transit_gateway` | It is the only host of its transit network, which can't hold anything else. |

## 6. Decisions

1. **One playbook or a flag on deploy-host?** *Recommended: a new `move-host.yaml`.* It can refuse to create a VM, lock two networks and copy secrets, none of which `deploy-host` should do for an ordinary deploy. Both share `host_deploy`.
2. **Where the file change lives.** *Recommended: a Python module (`plugins/filter/network_move.py`, next to `network_config.py`), with a thin `scripts/move-host` that edits the files on a workstation.* A terminal user then gets the same edit as the UI, not a list of instructions.
3. **How the run knows the source network.** *Recommended: `-e from=<src>`, checked against the VM's tag.* Reading only the tag would mean locking the second network after Proxmox had already been read.
4. **A gitea's runners, and clusters.** *Recommended: refuse at first.* Moving several hosts in one move (a gitea and its runners, or every node of a cluster) can come later, if it is ever needed. A cluster's move is more than a loop over hosts: every node's address changes, and for most types the address is part of a node's identity (RabbitMQ's `rabbit@<address>` names and its data under them, Kafka's static controller voters, etcd's peer addresses under k3s). If it is ever built, a type opts in with a hook of its own, `roles/<type>/tasks/move-cluster.yml`, the same shape as `safe-to-restart.yml` and `before-destroy.yml`, and only types with one are offered. Spark, whose nodes keep nothing by address, would be first; RabbitMQ and Kafka are better rebuilt on the target and their data moved.
5. **Follow-up deploys.** *Recommended: list them, and let the UI offer each one as a button.* Running them automatically redeploys routers in the middle of a move, which touches every host on both networks.
6. **deploy-host on a host tagged for another network.** *Recommended: warn and continue.* This keeps the documented path working. Stopping would be safer, but it changes [MOVING-HOSTS.md](../MOVING-HOSTS.md).
7. **Proxies.** *Recommended: refuse.* Moving one reroutes every route of both networks.

## 7. Phases

- [x] **Phase 0: [HOST-DEPENDENCIES.md](completed/HOST-DEPENDENCIES.md) phases 1–3.** The relationship graph, `uses:` and detection. Done in that plan.
- [x] **Phase 1: the file change.** `network_move.py`, reading `host_relations`: the edit, the list of changes and the refusals in sections 3.1 and 5, then validation as a whole, including clusters, service references with their `hand:` changes and transit `reach:` entries. `scripts/move-host`.
- [x] **Phase 2: the playbook.** `move-host.yaml`, the lock through `nixlab_lock_also` and its check against `from`, the step 2 check, the preflight, the secrets copy of `<host>` and `<host>-users` (`host_secrets` reading another network's store), and the follow-up list. The warning in `deploy-host` (decision 6).
- [x] **Phase 3: the server.** `POST /api/networks/{src}/move` (preview and save), `move-host` in `runs.ACTIONS`, with `nixlab_lock_also` set to `from` as for `transit_routers`, and **move pending** in the network model.
- [x] **Phase 4: the UI.** The dialog, the two-file review, **Move now** with the release chain, the follow-up buttons, and the **move pending** and ghost nodes on the diagram.
- [x] **Phase 5: docs.** [MOVING-HOSTS.md](../MOVING-HOSTS.md) (the playbook, the UI), [ui/README.md](../../ui/README.md), [networks/README.md](../../networks/README.md), and a decision in [ARCHITECTURE.md](../ARCHITECTURE.md).
- [x] **Phase 6: live.** On the test pair from [test-transit](../../networks/examples/test-transit/README.md) (F6: `test` and `test2` with `test-tgw`), with VM IDs from the test range: move a webserver from `test` to `test2` and back, a runner, a host with a data disk (then check its data is still there), and a postgres host used by a jupyter's `connections:` on the other network, so its login changes between the store and `hand:` keys. Check a `reach:` across the gateway is rewritten. Interrupt one move after the switch and run again.

## 8. Tests

- **The file change** (in `tests/test_move_host.py`; `test_move.py` is the template move's): each row of 3.1, each refusal in section 5, comments kept, a moved application settings file, a result that is invalid as a whole, and a host with no VM.
- **The lock:** a `move-host` run whose `nixlab_lock_also` doesn't name `from` stops, and a busy second network.
- **The playbook's checks**, with a fake Proxmox config: a missing VM, a VM with the wrong tag, a name already taken on the target, target secrets that differ (in `<host>` or `<host>-users`), and missing `hand:` keys.
- **The server:** a conflict on either file's hash, a busy network, one commit holding both files.
- **The UI**, in the headless harness: the dialog's groups, the review, and the **move pending** node.

## 9. Stories

One commit each, pushed, in this order. Each names its story (`M1.1: …`).

- [x] **M1.1 Refusals and the host's own entry.** `plugins/filter/network_move.py`: `move_plan(configs, host, dst, ip, zone, gitea)` from the network files as data. The refusals in section 5 (router, openbao, `core`, proxy, transit gateway, cluster nodes, a gitea with runners, an unknown network, the same network, a DMZ the target hasn't got). The edits to the host's own entry in 3.1, as editor changes relative to the entry, each with its reason: `ip` and `zone`, `reach`, `expose`, `proxy`, `aliases`, `settings.gitea`, and the entry's own `uses:`, `uses_ignore` and service references. Tests in `tests/test_move_host.py`.
- [x] **M1.2 Other entries that name the host.** The other rows of 3.1: DMZ `reach:` on the source, other networks' `reach: <src>.<host>` (upstream and transit, with the gateway's tables checked), `uses:` and `uses_ignore` naming it, other hosts' service references, runners of a moving gitea as a blocker, the moved application settings file and layout entry, the `reach:` entries offered for uses that would be left unopened (ticked by default, each with an id to leave it out), the logins that change between the store and `hand:` keys, and the detected relationships listed to check by hand.
- [x] **M1.3 Applying it, and `scripts/move-host`.** `move_texts`: the plan applied to the files' texts through `editor.apply`, keeping comments (the entry is cut out with `item_yaml` and appended whole), and checked as a whole with every network file and the application settings. `scripts/move-host`, which writes the files on a workstation and prints the changes, with `--dry-run`. Tests for kept comments, an invalid result and the script. (A host with no VM is the same file change; the server's preview says so, in M3.1.)
- [x] **M2.1 `move-host.yaml`: the lock and the step 2 check.** The playbook, asserting `nixlab_lock_also` names `from`; `move_host_state(vm config, entry, from, network)` deciding move, redeploy or stop; and its tests with fake Proxmox configs (a missing VM, the wrong name, the wrong tag, already moved). The playbook already does steps 5 and 6 (`host_deploy`, both diagrams). Its filters are named `host_move_*`, since the template move has `move_plan`.
- [x] **M2.2 The preflight and the secrets copy.** Step 3's checks (a name already taken on the target, the source secrets readable, the target's the same or empty, `hand:` keys filled, the target's router and signer), and step 4: `<host>` and `<host>-users` copied through `host_secrets` from the other network's store. Tests for the comparisons. *Done:* the name check is network_config's against Proxmox, and the `hand:` keys and the signer are checked by the deploy's prepare, before it changes the VM; the run checks the target's router and copies each set to `secrets/<network>/<name>.env`, which that deploy imports, stopping when the target holds other values.
- [x] **M2.3 The follow-ups and the deploy-host warning.** Step 7: the follow-up list (`move_followups`) with `-e follow_ups=true`, and the warning in `deploy-host` for a host tagged for another network (decision 6).
- [x] **M3.1 The move endpoint.** `POST /api/networks/{src}/move/preview` and `POST /api/networks/{src}/move`: both files' hashes and the settings file's, both networks' locks, validation as a whole, one commit holding both files, the moved settings file and the layout, then a push. Tests. The preview also says whether the host has a VM, and lists the follow-ups. Committed with M3.2, as they share the server's run request.
- [x] **M3.2 Runs and move pending.** `move-host` in `runs.ACTIONS` with `nixlab_lock_also`, and **move pending** in the network model (the host's VM still tagged for another network), with the ghost on the source. Tests.
- [x] **M4.1 The dialog and the review.** **Move to network…** in the host panel, the dialog's fields and its kept, changed and dropped groups with blockers and offers, and **Review and save…** with both diffs. Headless harness check.
- [x] **M4.2 Moving from the UI.** **Move now** with the release chain, the follow-up buttons, the **move pending** node and the ghost on the diagram, and the router deploy warning while a move is pending. *Done as:* `ui/web/src/NetworkMove.tsx` with M4.1, in one commit. Move pending is a notice in the host's panel with **Move now**, and the ghost is a notice on the source network's page, linking to the host where it now is and warning against deploying that router first; neither is drawn on the topology yet.
- [x] **M5.1 Docs.** Phase 5.
- [x] **M6.1 Live.** Phase 6, on the test pair. *Done 2026-12-26*, on `test`, `test2` and `test-tgw` (VMs 901–920, destroyed afterwards), with `scripts/move-host` and `move-host.yaml`:
  - `test.test-web` to `test2`; `test.test-nats` (a data disk, file secrets) to `test2` and back, its data disk's marker file still there each time, its secrets copied the first time and found the same the second; `test2.test2-web` to `test`, whose `reach:` across the gateway was dropped and whose `uses:` became a bare name.
  - The first move stopped after the switch, waiting for SSH on the new address (the first fix below). Run again, it failed the same way. With the fix, running it once more carried on as a redeploy: it found the VM where it had been and finished the move. That covered the plan's interrupted-move check.
  - `-e follow_ups=true` redeployed both routers and the proxy. Without it, `verify-network` failed on exactly what the follow-up list names (stale DNS records and transit rules on the routers) until those routers were redeployed.
  - Not live: a runner (it needs a gitea on the target) and a login moving to `hand:` keys. Both are covered by the unit tests.
  - **Found and fixed:**
    - A clone runs on the address `first-address.py` sets at boot ([TEMPLATE-IP.md](TEMPLATE-IP.md)), so its static `network-addresses-ens18` unit has never run, and a switch doesn't restart a unit that isn't running. Any address change of a VM that hasn't rebooted since it was cloned waited for a reboot: a move between networks, and a move to the DMZ too. `nixos_base`'s `switch.yml` now flushes the old address and starts that unit after the background switch when the new address isn't there, with the default route and the nameservers. (Checked live as a shell task; it then became a `/bin/sh -c` script in the switch's `argv`, so the switch still always takes the pinned nixpkgs, as `test_pin.py` requires. That form was checked with Ansible locally and in `tests/test_move_host.py`.)
    - `scripts/move-host` and the dialog listed every warning of every network file. They now list only the ones the move adds.
