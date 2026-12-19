# Plan: deploy a network's independent hosts at the same time

`deploy-network` deploys one host at a time (`serial: 1`). Once [TEMPLATE-IP.md](../TEMPLATE-IP.md) gave each new clone its own address, the only reason left for that is order: the router must come first, then OpenBao, then each host after the hosts it depends on ([ARCHITECTURE.md](../../ARCHITECTURE.md) decision 5). [HOST-DEPENDENCIES.md](HOST-DEPENDENCIES.md) made those dependencies explicit as graph edges. So hosts with no path between them can be deployed at the same time.

What doesn't change:

- **Locks.** One run per network, and the template lock taken shared ([nixlab_lock.py](../../../plugins/callback/nixlab_lock.py)). Different networks can already be deployed at the same time. Within a network, the parallel deploys happen inside one `deploy-network` run, never in two runs.
- **`deploy-host`.** It deploys one host, so `serial: 1` there changes nothing. Deploying a chosen set of hosts is out of scope (section 7).
- **The clone path.** `proxmox_vm`, placement, the MAC check and the switch work per host as they do now.

The new flow for `deploy-network`:

1. **Levels.** The deploy order becomes a list of levels instead of a flat list. On an isolated network the router is alone at level 0, then the openbao host alone, if there is one. After that, each level holds the hosts whose dependencies on this network are all in earlier levels. Hosts in a level keep file order.
2. **Batches.** Each level is cut into batches of at most `deploy_parallel` hosts (default 3, decision 2). The play runs those batches in turn through Ansible's `serial` list, so no batch crosses a level boundary.
3. **Failures.** A host that fails drops out, and the other hosts in its batch finish. Then the run stops before the next batch (decision 3).
4. **`-e deploy_parallel=1`** gives today's behavior: the same flat order as now, one host at a time.

## Progress

All phases are done (2026-12-19). `deploy-network` deploys up to 3 hosts at once by default. The decisions in [section 6](#6-decisions) were taken as recommended on 2026-12-19. A small thing found on the way, not changed here: when nats's `prepare.yml` refuses its login, the reason is hidden by that task's `no_log`, so the run shows only that it failed.

- [x] Phase 0: checks on throwaway VMs (section 1). All three questions answered yes; see [the results](#phase-0-results-2026-12-19). Step 4 moved into phase 1, where it tests the fix.
- [x] Phase 1: fix the races that running hosts in parallel would cause (section 2). `throttle: 1` on the three `known_hosts` tasks in `nixos_base` (`placement.yml`, `identity.yml`, `switch.yml`), and comments on the two shared certificate copies. Phase 0's step 4, run against a scratch file: eight hosts each removing their own entry at once (`-f 8`) left 3, 3, 7, 2 and 5 entries in five runs without `throttle`, and none in five runs with it. `tests/test_parallel_deploy.py` requires `throttle: 1` on every `known_hosts` task in the deploy roles (it fails on the three without the change). The unit suite passes (1097 tests).
- [x] Phase 2: the levels and batches filter (section 3). `network_config_deploy_batches` returns `levels`, `batches`, `sizes` (for `serial`) and `order`. `deploy_parallel_error` checks the value (1 to `DEPLOY_PARALLEL_MAX`, 8), and `DEPLOY_PARALLEL_DEFAULT` is 3. `network_config_deploy_order` shares its edge reading (`_deploy_needs`) and is unchanged. Tests in `tests/test_parallel_deploy.py`: levels, the router and openbao alone, chains, a cycle, other networks' and non-ordering edges ignored, a runner after its gitea from the fixture files, batches at the cap and never across levels, `parallel` 1 equal to today's order on the fixtures, string values, no hosts, and the value check.
- [x] Phase 3: `deploy-network` runs batches (section 4). `deploy_parallel` is checked before anything changes and defaults to 1 until phase 5 (decision 5). The plan message lists the levels when it's above 1. The deploy play's `serial` is the plan's batch sizes, with `1` when `hostvars` doesn't exist (`--syntax-check`). The play has no `any_errors_fatal`, and its last task stops the run, naming the failed hosts and those not started. `forks = 10`, and comments in `inventory.yml` and `host_deploy`. Checked with a harness built from the playbook's own tasks, with `host_deploy` swapped for a stub, on the lab fixture plus four webservers, a gitea and a runner. With 3: `[router]`, `[postgres, w1, w2]`, `[w3, w4, gitea]`, `[runner]`. With w2 failing: postgres and w1 finished, the message listed w3, w4, gitea and runner as not started, the later plays didn't run, and the exit code was 2. With 1: the old order and message, and the run stops at w2. 9 is refused. `--syntax-check` passes on every playbook, and so does the unit suite (1117 tests).
- [x] Phase 4: the UI's deploy option (section 5). Run actions can now take a whole-number option, `(extra var, lowest, highest)` in `runs.ACTIONS`, and `deploy-network` takes `parallel` as `deploy_parallel`, 1 to 8. `RunRequest.options` is `dict[str, bool | int]`, which keeps `true` a bool and `3` an int. The network page has no separate deploy dialog: the **Hosts at a time** select (1 to 8, default 1 until phase 5) sits next to **Restart VMs whose CPU or memory changed**, with the note as its `title`. It is sent with every network deploy, including from the review drawer, and a rerun repeats it. Tests: the option passed through, bad values refused (0, 9, booleans, strings, 2.5), the real action's limits, and the request model's types. Typecheck and build pass. The actions row was checked in light, dark and at 400px with a static page using the real stylesheet. The unit suite passes (1120 tests).
- [x] Phase 5: docs and rollout. **Docs:** README (how `deploy-network` orders and batches hosts, and the clone-address paragraph), [networks/README.md](../../../networks/README.md) (deploy order, and that file order doesn't order hosts any more: use `uses:`), [roles/README.md](../../../roles/README.md) (`host_deploy`'s tasks run for several VMs at once, and shared files on localhost need `throttle: 1`), ARCHITECTURE decisions 5 and 8. **Live test** on a scratch copy of `networks/examples/test.yaml` with two more hosts: test-nats (VM 904, 10.9.0.12, 1 GB data disk) and test-web2 (VM 905, 10.9.0.13). The router was VM 901 at 192.168.1.90, web VM 902 and the DMZ proxy VM 903, on the existing vmbr2 and vmbr6. Nothing ran against agent-developer or VMs 301–310.
  1. From nothing, with `deploy_parallel=3` and a too-short nats password: the plan was *2 steps: test-router; test-web, test-proxy, test-nats, test-web2*. The router deployed alone. Then web, proxy and nats started together, and nats failed in `prepare.yml` before its VM was made. Web and proxy finished their deploys, each was reported as *deployed, but the run stops here: test.test-nats failed. Not started: test.test-web2*, and the run exited 2. Proxmox had VMs 901–903 and no 904 or 905.
  2. With a valid password: batches `[router]`, `[web, proxy, nats]`, `[web2]`. Nats and web2 were new clones, and every host was found at its own address ("It stays there"). The network checks at the end passed. Exit 0.
  3. Again: only the tasks that always report a change, plus tags on three VMs. Exit 0. `verify-network` then passed.
  4. `destroy-network -e confirm_destroy=test` removed VMs 901–905, their volumes and their `known_hosts` entries. The bridges were kept, as they were there before. `networks/test.yaml` and `secrets/test/test-nats.env` were deleted; `secrets/test/test-proxy-ca.crt` was there before and stays.

  Then the default went from 1 to 3 in the playbook and the UI. `tests/test_parallel_deploy.py` checks that the playbook, the UI and `DEPLOY_PARALLEL_DEFAULT` agree, as do the limits. `--syntax-check` passes on every playbook, typecheck and build pass, and the unit suite passes (1121 tests).

### After rollout: the first parallel home deploy (2026-12-19)

From the UI on the UI machine, release `2026-12-18.7`: *2 steps: home.openbao; home.nats, home.ws, home.gitea (3 at a time)*. Every host was found at its own address and stayed there, the network checks passed, and nothing failed. But ws and gitea each tried the old template's address, 192.168.1.10, before their own, which cost them 20 s each. Had anything answered there, they would have connected to it, and the MAC check would have stopped their deploys.

The cause: Ansible runs an `include_tasks` once for every host whose loop item is the same, in the position the first of those hosts gave it. Every existing VM's places to look end with 192.168.1.10, so that item was shared by nats, ws and gitea. It ran in nats's place, second, before ws's and gitea's own addresses came up. A local playbook reproduced it, and giving each host's items its own value put the order back. The fix: `placement.yml` adds `for_host` (the inventory name) to each place before the loop. `tests/test_parallel_deploy.py` now requires every looped include in the deploy roles to carry its host. The fallback itself goes with TEMPLATE-IP's follow-up.

Also seen, not changed: task names are templated with the first host in a batch, so with several hosts a task can read "Look for nats" or "Forget old SSH host key for 192.168.1.18" for all of them. The results under each name are the right host's own.

## 1. Phase 0: what to prove first

Run on throwaway VMs from a scratch copy of [networks/examples/test.yaml](../../../networks/examples/test.yaml), with VM IDs in the 900s, as TEMPLATE-IP's phase 0 was. **Nothing runs against agent-developer or VMs 301–310.**

1. **Parallel linked clones of one template.** Start three clones of template 110 through the API with the automation token, at the same time. Each must answer 200 and boot on its own cloud-init address. I expect Proxmox to take only a shared lock on a template while cloning it, but it hasn't been tested here. If the clones collide (`VM is locked (clone)`), the clone task gets `throttle: 1` and the rest stays parallel.
2. **A `serial` list from a fact.** A play with `serial: "{{ hostvars['localhost'].deploy_batches }}"`, where an earlier play sets the fact. It must run the batches as given, including batches of different sizes. If Ansible won't take the list from `hostvars`, fall back to an extra var that the first play can't set: then `deploy-network` re-runs itself, or the UI computes the batches. Both are worse, which is why this is checked first.
3. **Stopping after a batch.** In a batch of three where one host fails, the other two must run every remaining task, and no later batch may start (section 4.2).
4. **`known_hosts` under parallel writes.** Before the phase 1 fix, three forks removing different entries at once lose updates now and then. After it, they don't. This is a test of the fix, not a blocker.

### Phase 0 results (2026-12-19)

1. **Parallel clones work.** Three `POST …/qemu/110/clone` calls (linked, `full=0`, new IDs 900, 901 and 902) were sent at the same moment with the automation token. All three answered 200, and their tasks started in the same second and ended `OK`. Each clone had its own `vm-<id>-disk-0` and `vm-<id>-cloudinit`, and none was left locked. The clone needs no `throttle`. Booting on a cloud-init address was proven in TEMPLATE-IP and isn't repeated here; phase 5's live deploy boots several clones at once. All three VMs were destroyed with `purge=1`, and `local-lvm` has no volume left from them. Nothing ran against agent-developer or VMs 301–310.
2. **`serial` from a fact works** (ansible-core 2.21.4). With `serial: "{{ hostvars['localhost'].sizes }}"` and `sizes: [1, 1, 3, 2]` set by an earlier play, seven hosts ran as `[h1]`, `[h2]`, `[h3, h4, h5]`, `[h6, h7]`.
3. **The stop works.** With h3 made to fail in the batch of three, h4 and h5 ran their remaining task. Then the check (`any_errors_fatal` on the task) failed on both, naming h3. h6 and h7 never started, the later plays didn't run (as with a failure today), and the run exited 2. An unreachable host is caught the same way. With `run_once` on the check, one surviving host is still marked failed, so the check runs on every surviving host, and its message says that host deployed (section 4.2). A failure in a batch of one stops the play before the check, as now.

## 2. Races in the per-host tasks

Every task in `host_deploy` runs for each host in a batch at the same time, and the ones delegated to localhost all run on the workstation. Each task that writes something checked:

| Task | Writes | Parallel safe? | Change |
|---|---|---|---|
| `placement.yml` "Forget old SSH host key", `identity.yml` "Forget the template's host key", `switch.yml`'s `known_hosts` task | `~/.ssh/known_hosts` on the workstation | **No.** The module reads the whole file, changes it and writes it back, so one fork can undo another's change. That shows up later as a host-key failure, not as a wrong VM (the MAC check runs before any change). | `throttle: 1` on each of them. OpenSSH's own `accept-new` appends can still be lost to one of these rewrites, which is harmless: the next connection records the key again. |
| `host_secrets` `append.yml` | `secrets/<network>/<host>.env` | Yes, one file per host | none |
| `host_secrets` "Copy OpenBao's certificate to the router", `tls-cert.yml` "Copy the authority's certificate to the router" | `/tmp/nixlab-<instance>-tls.crt` on the router, shared by every host | Yes. `copy` writes a temporary file and renames it, and every host copies the same content. A reader sees the old file or the new one, never half of one. | none; a comment saying why |
| OpenBao tokens and certificates | one token and certificate per host | Yes | none |
| `proxmox_vm` clone | an LVM-thin volume on a shared pool | LVM locks its own metadata; template locking is checked in phase 0 | `throttle: 1` on the clone only if phase 0 needs it |
| Proxmox notes, tags, cloud-init | one VM each | Yes | none |
| `switch.yml`'s `nixos-rebuild` | on the VM | Yes, but each build runs on the same Proxmox host, which is what the cap is for (decision 2) | none |

Nothing a host's deploy does writes to another host's VM. The only cross-host work happens at the deploy level: `host_secrets` and `tls-cert` talk to OpenBao, `gitea_runner` asks its gitea for a registration token, and everything goes through the router. Each of those is an ordering edge (`secrets`, `pki`, `runner`, `router` in `ORDERING_SOURCES`), so the target is always in an earlier level.

Runtime dependencies that aren't edges (a service that wants another service up when it starts) are only ordered when a `uses:` says so. No current host type has one. Gitea, lldap and Grafana keep their databases on their own disks, and the proxy's and monitoring's checks don't need their backends. Today file order hides any that are missing. Once hosts run in parallel, a missing `uses:` can matter (decision 4).

## 3. Levels and batches

A new filter, `network_config_deploy_batches(inventory, network, parallel)` in [network_config.py](../../../plugins/filter/network_config.py), next to `network_config_deploy_order`. It returns `{levels: [[host IDs]], batches: [[host IDs]], sizes: [int], order: [host IDs]}`:

- **levels:** the router alone, then the openbao host alone, then the other hosts in levels. A host goes in the first level after every host it depends on through an ordering edge on the same network. Edges to other networks are ignored, as they are now: those hosts aren't in this run. Within a level, hosts keep file order.
- **Cycles:** hosts in a cycle, and those that wait on one, each get a level of their own, in file order. That's what happens to them today.
- **batches:** each level cut into pieces of at most `parallel` hosts, in order.
- **order:** the batches flattened, for the plan message and the inventory. With `parallel` 1, `order` is `network_config_deploy_order`'s list unchanged and every batch has one host. One host at a time behaves exactly as it does now.

`network_config_deploy_order` stays: `verify-network` and the new filter's `parallel` 1 case use it, and its tests stay as they are.

## 4. The playbook

### 4.1 Batches

In [deploy-network.yaml](../../../playbooks/deploy-network.yaml):

- The first play works out the batches instead of `deploy_order`, and checks that `deploy_parallel` is a whole number from 1 to 8. The plan message lists the levels: `Deploying network lab in 3 steps: router; openbao; postgres, web, nats (3 at a time).`
- The deploy play gets `serial: "{{ hostvars['localhost'].deploy_batch_sizes }}"` (batch sizes in inventory order) and keeps `order: inventory`. `network_config`'s `inventory.yml` adds hosts in `order`, as now.
- [ansible.cfg](../../../ansible.cfg) gets `forks = 10`. The default of 5 would already cover a batch of 3, but tasks delegated to localhost take forks too, and the cap may go up.

The plays after the deploy (diagram, checks, report) don't change: they already run over the whole group.

### 4.2 A failure

Today the play has `any_errors_fatal: true`. That stops every host in the batch after the task that is running, which could catch another host between starting a background switch and moving its card in `switch.yml`, and leave it half moved. Instead:

- `any_errors_fatal` comes off the play. A host that fails drops out, and the others in its batch run to the end.
- A last task in the deploy play, with `any_errors_fatal: true` on the task only, fails when `ansible_play_hosts_all | difference(ansible_play_hosts)` isn't empty. That means some host has failed, and since an earlier failure would already have stopped the play, it's a host in this batch. Phase 0 step 3 confirmed it. The check fails on each host that finished, so the recap marks those hosts failed too. Its message says so: *Deployed, but stopping here: lab.web failed. Not started: ….*
- The message names the failed hosts and the hosts not started yet. As now, running the deploy again picks up from there: hosts that are already deployed only get checked.

When every host in a batch fails, Ansible stops the play by itself.

### 4.3 What the output looks like

The linear strategy runs each task on every host in the batch before going to the next task. The terminal shows each task once with a line per host, as the check play does today, so nothing is interleaved line by line. The UI's run view is already a grid of hosts and tasks ([Runs.tsx](../../../ui/web/src/Runs.tsx) `grid`), so it shows a batch as several columns filling at once.

## 5. Web UI

- `deploy-network` in `runs.ACTIONS` ([runs.py](../../../ui/server/runs.py)) takes a `parallel` option that becomes `deploy_parallel`, checked as 1 to 8, as `restart` becomes `proxmox_vm_restart`.
- The network page's actions row gets a **Hosts at a time** select, beside the restart checkbox (there is no separate deploy dialog), with a note in its `title`: *Hosts that don't depend on each other are deployed together.*
- The topology view and the deploy-blocked notices don't change.

## 6. Decisions

1. **How to run levels.** *Recommended: one play, with a `serial` list built from the levels.* Plays are fixed when the playbook loads, so one play per level would need a fixed number of plays. The `free` strategy with wait tasks would let a host start as soon as its own dependencies finish, which is faster, but a host could then wait on a host that failed in the same run, and it's much harder to follow.
2. **How many at once.** *Recommended: `deploy_parallel`, default 3, at most 8.* Every deploy runs `nixos-rebuild` on the VM, and they all share the Proxmox host's CPU, disk and network. Three gives most of the gain on a network the size of home's. The limit of 8 stays under `forks`.
3. **A failure in a batch.** *Recommended: the others in the batch finish, then the run stops* (section 4.2). The alternative, `any_errors_fatal` as now, stops them in the middle of their deploy.
4. **File order stops meaning anything between hosts without an edge.** *Recommended: accept it, and say so.* ARCHITECTURE decision 8 and [networks/README.md](../../../networks/README.md) say that hosts after the router and OpenBao deploy in list order. They will say instead that only dependencies order them, and that a `uses:` is how to make one host wait for another. With `-e deploy_parallel=1`, list order still applies. The alternative is a per-host `after:` key. That's a second way to say what `uses:` says, so it's left out unless something needs it.
5. **The default from the start.** *Recommended: 3, once the live test in phase 5 passes on the test network.* Until then the code ships with the default at 1. (Done: 3 since phase 5.)

## 7. Out of scope

- Deploying a chosen set of hosts (`deploy-host -e hosts=a,b`, or selecting several hosts in the UI).
- Two runs on the same network at the same time.
- Parallel `destroy-network`. Its reverse order has the same shape, but a destroy is rare, and there's nothing to gain while it's guarded.
- Removing the old-template fallback at `template_ip` from placement, which is TEMPLATE-IP's follow-up. Until then, two old-template VMs deployed in one batch could both be probed at 192.168.1.10. The MAC check stops the wrong one, which then fails cleanly. It does no harm, and it ends with the fallback.

## 8. What changes, by file

| File | Change |
|---|---|
| [plugins/filter/network_config.py](../../../plugins/filter/network_config.py) | `network_config_deploy_batches` |
| [playbooks/deploy-network.yaml](../../../playbooks/deploy-network.yaml) | Batches, `deploy_parallel`, the plan message, the failure check in place of `any_errors_fatal`, header comment |
| [roles/network_config/tasks/inventory.yml](../../../roles/network_config/tasks/inventory.yml), [roles/host_deploy/tasks/main.yml](../../../roles/host_deploy/tasks/main.yml) | Comments that say `serial: 1` |
| [roles/nixos_base/tasks/placement.yml](../../../roles/nixos_base/tasks/placement.yml), [identity.yml](../../../roles/nixos_base/tasks/identity.yml), [switch.yml](../../../roles/nixos_base/tasks/switch.yml) | `throttle: 1` on the `known_hosts` tasks |
| [roles/host_secrets/tasks/main.yml](../../../roles/host_secrets/tasks/main.yml), [roles/nixos_base/tasks/tls-cert.yml](../../../roles/nixos_base/tasks/tls-cert.yml) | A comment on the shared certificate copy |
| [roles/proxmox_vm/tasks/main.yml](../../../roles/proxmox_vm/tasks/main.yml) | `throttle: 1` on the clone, only if phase 0 needs it |
| [ansible.cfg](../../../ansible.cfg) | `forks = 10` |
| [ui/server/runs.py](../../../ui/server/runs.py), [ui/server/app.py](../../../ui/server/app.py), [ui/web/src/App.tsx](../../../ui/web/src/App.tsx), [api.ts](../../../ui/web/src/api.ts) | The `parallel` option |
| [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) | Decisions 5 and 8 |
| [README.md](../../../README.md), [networks/README.md](../../../networks/README.md), [roles/README.md](../../../roles/README.md) | "Deploys still work on one VM at a time", deploy order, `deploy_parallel` |

## 9. Tests

- **The filter** (`tests/test_parallel_deploy.py`): a network with no router; an isolated network with router and openbao; a runner after its gitea, in a later level; `uses:` chains; a cycle; edges to other networks ignored; file order within a level; batches cut at the cap and never across levels; `parallel` 1 giving exactly `network_config_deploy_order`'s list.
- **The playbook:** the batch sizes reach `serial`, and a bad `deploy_parallel` is refused before anything changes. The `throttle` tasks are checked by the existing task tests, if they read the roles, or by a small new one.
- **The UI server:** `parallel` is passed through, and out-of-range values are refused.
- **Live, phase 5:** deploy the scratch test network from nothing with `deploy_parallel=3`. The router goes alone, then the LAN and DMZ hosts together. Then deploy it again, which only checks. Then deploy it with one host made to fail in its `prepare.yml`: its batch siblings finish, the run stops, and the next run completes. Then `verify-network`. Remove the throwaway VMs and their `known_hosts` entries afterwards. Deploying home's real network in parallel is the user's call, after that.
