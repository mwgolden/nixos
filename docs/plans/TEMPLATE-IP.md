# Plan: new clones get their own address from Proxmox cloud-init, not the template's static IP

Every host still ends up on the static address in its network file. What changes is that a new clone starts there, instead of starting on the template's address and moving.

Today the template boots on a fixed address, `template_ip` (192.168.1.10 in [proxmox/vars.yaml](../../proxmox/vars.yaml)). Every new clone comes up there on `vmbr0`. `placement_candidates` looks for it there, and `switch.yml` then moves it to its own address, and to its own bridge if it lives on an isolated network. That has costs:

- **One clone at a time.** Two new clones would share 192.168.1.10. This is part of why `deploy-host` and `deploy-network` run with `serial: 1` ([ARCHITECTURE.md](../ARCHITECTURE.md) decision 5).
- **A reserved address everywhere.** The validator, the UI's checks, the home network file's `reserved:` comment and `ui-host.yaml` all treat `template_ip` as taken.
- **Host-key churn.** Each clone arrives at the same address with the template's host key, so `placement.yml` keeps forgetting `known_hosts` entries for 192.168.1.10.
- **A stray VM can take the address.** Anything left on 192.168.1.10 (a half-deployed clone, the template booted by hand) is found instead. The MAC check in `identity.yml` stops the deploy, but only after it has logged in.
- **Every first deploy is a move.** Background switch, card move, reconnect: the most fragile path in `switch.yml` runs for every new host.

The new flow:

1. **Clone** from the template. The template carries a cloud-init drive, and each clone gets its own.
2. **Before the first start**, the deploy sets the clone's cloud-init network settings from its network file: `ipconfig0: ip=<attach.ip>/<prefix>,gw=<gateway>` and `nameserver`. It also puts net0 straight onto its final bridge (`vm.attach.bridge`).
3. **First boot.** A small unit in the template reads the cloud-init drive and brings `ens18` up on that address.
4. **The deploy connects to the final address**, directly or through the network's router, as it would for an existing VM. It installs `network.nix` with the same static address and switches. `connect.ip == final.ip`, so there is no move.

The Proxmox template stays generic: it has no address of its own. Each clone's address is in its own Proxmox configuration, where Proxmox's UI shows it too.

## Progress

All phases are done, including the rollout (2026-12-18). Template 110 was rebuilt in place, and every existing VM, all linked clones of it, kept running. One follow-up is left, from decision 4: remove the old-template fallback at `template_ip` after one release. Phase 0 showed the automation account needs no change, and that the guest sees the cloud-init drive ([section 1](#phase-0-results-2026-12-18)). The decisions in [section 6](#6-decisions) were taken as recommended on 2026-12-18.

- [x] Phase 0: test the automation account and a cloud-init drive on a throwaway clone. All calls answered 200 with the token as it is. Fixture: [tests/fixtures/cloudinit/network-config.yaml](../../tests/fixtures/cloudinit/network-config.yaml).
- [x] Phase 1: the template (cloud-init drive and first-boot address unit). [proxmox/template/first-address.nix](../../proxmox/template/first-address.nix) and [first-address.py](../../proxmox/template/first-address.py), with tests in `tests/test_first_address.py`. `create-template.yaml` adds `ide0` (`template_cloudinit_storage`) and `citype: nocloud`. `install-nix.yaml` gives the template VM `template_ip` through cloud-init for its own checks, requires the unit's journal line, and clears the address before converting. Built as a throwaway template at VM 900 from the existing ISO (`-e template_vm_id=900`), with 110 untouched. A linked clone given 192.168.1.240 answered SSH there 21 s after start, with its route and DNS set and nothing on 192.168.1.10.
- [x] Phase 2: the deploy sets cloud-init and the bridge before the first start, and finds the clone on its final address. `proxmox_vm` refuses to clone a template without a cloud-init drive ("rebuild it with ./bootstrap.sh --force"; added to the plan while building it, so the gap before the rebuild fails cleanly). It puts a new clone's net0 on `proxmox_vm_net0_bridge` and sets `proxmox_vm_cloudinit` (filters `proxmox_cloudinit_wanted`, `proxmox_cloudinit_changes`, `proxmox_has_cloudinit`), and keeps it in step on VMs that have the drive. The search domain is set only for hosts that boot on an isolated segment, not a router. A new clone's only placement candidate is its attach address. Tested by deploying a throwaway copy of `networks/examples/test.yaml` from template 900: router at 192.168.1.90 on vmbr0, web at 10.9.0.11 on vmbr2 and the DMZ proxy at 10.9.1.10 on vmbr6, each found where it booted ("It stays there"). A second deploy changed only the always-changed tasks and skipped the cloud-init step. `verify-network` passed.
- [x] Phase 3: the static side (`network.nix`, validation, `template_ip`). `network.nix.j2` turns DHCP off (globally and on `ens18`). The template-address check now calls it "the template build's address", in the validator, `ui_host_errors`, the fixtures' comments, `networks/README.md` and `README.md`. The `template_ip` comment in `proxmox/vars.yaml` says deploys don't use it. Decision 2 (keep `ipconfig0` in step) was built in phase 2. Tested by redeploying the test network (the router's `network.nix` turns DHCP off and no `dhcpcd` runs) and `verify-network`. The unit suite passes once `networks/test.yaml` and the sourced `proxmox/.env` are out of the way: with them present, `test_examples_are_valid_next_to_your_networks` sees the copied example twice and `test_install_home_core` sees the key path.
- [x] Phase 4: `ui-host.yaml`. The UI machine's new clone gets its home LAN bridge and cloud-init address from `ui_host_vm`'s `final` (`ui_host_places` gives only its own address), and only its own address's host key is forgotten. Tested with a throwaway UI machine (VM 904, `nixlab-ci`, 192.168.1.91) from template 900, using scratch copies of the network files (home only, with no OpenBao PKI, so no certificate was requested). It was found at 192.168.1.91, passed the MAC check, got its own host keys and took the plain switch. The first run stopped at the install step because the phase 4 edits weren't committed yet. It was run again after this commit; see phase 5.
- [x] Phase 5: the template-address reasons for `serial: 1`, docs, rollout. **Docs done:** README (deploy steps, addressing table, why one VM at a time, SSH host keys, what the `/vms` and `/storage` permissions cover), ARCHITECTURE decisions 3, 5 and 10, the `proxmox_vm` row in roles/README. `MOVING-HOSTS.md` never mentions the template address, and `nixos_base` has no README. The UI machine test from phase 4 was finished after its commit. A second run of `ui-host.yaml` on VM 904 found it at its own address and skipped the cloud-init step. The old-template fallback at 192.168.1.10 was tried and timed out harmlessly. A third run completed the install. All throwaway VMs (900–904), their volumes and their `known_hosts` entries were removed afterwards. Bridges vmbr2 and vmbr6 were already there and were kept. The unit suite passes (1096 tests). **Rollout (2026-12-18):** step 3: `./bootstrap.sh --force` rebuilt template 110 in place from the existing ISO. The first-boot unit's journal check passed, and the template has `ide0` (cloud-init) and `citype: nocloud`, with no `ipconfig0` or `nameserver` left. Every other VM was still running afterwards. Step 5: `deploy-host.yaml -e network=home -e host=nats` passed. VM 118 was found at 192.168.1.18 ("It stays there"), and the cloud-init step was skipped, because 118 came from the old template and has no cloud-init drive. Its `network.nix` now turns DHCP off. `dhcpcd`, which ran before the redeploy, is now inactive. The address, default route, resolver and `nats` are unchanged.

## 1. The automation account

The deploys log in as `ansible@pve!automation` ([README.md](../../README.md#creating-the-proxmox-user-and-api-token)). The new calls:

| Call | Privileges |
|---|---|
| Add a cloud-init drive to the template (`ide0: local-lvm:cloudinit`) | `VM.Config.Disk` on the VM, `Datastore.AllocateSpace` on `local-lvm` |
| `citype=nocloud` on the template | `VM.Config.Cloudinit` |
| Set `ipconfig0`, `nameserver`, `searchdomain` on a clone | `VM.Config.Cloudinit` and/or `VM.Config.Network` (Proxmox checks these per option) |
| Clone a template that has a cloud-init drive | `VM.Clone`, plus `Datastore.AllocateSpace` for the clone's own cloud-init volume |
| `GET …/qemu/<vmid>/cloudinit/dump?type=network` (see what Proxmox will hand the guest) | `VM.Audit` |

### Checked on 2026-12-18 (read-only, nothing changed)

- Proxmox is **8.1.3**.
- `GET /access/permissions` with the token lists, on `/vms`: `VM.Clone`, `VM.Config.Cloudinit`, `VM.Config.Network`, `VM.Config.Disk`, `VM.Config.Options` and `VM.Audit` (all from `PVEVMAdmin`). On `/storage/local-lvm` it lists `Datastore.AllocateSpace`. Privilege separation is off.

**On paper the account needs no change.** Phase 0 proved it on throwaway VMs (results below). The steps it ran:

1. Clone template 110 to a spare VM ID through the API with the token. Add `ide0: local-lvm:cloudinit`, set `citype=nocloud`, and set `ipconfig0`, `nameserver` and `searchdomain` to a free test address on `vmbr0`. Each call must answer 200. A 403 names the missing privilege, which then goes into the README's `pveum` steps.
2. `GET cloudinit/dump?type=network` and keep the output. It is the fixture for the guest-side parser's tests (section 2.2), and it shows how Proxmox 8.1 writes the network config: format version, interface naming, MAC.
3. Boot the clone, log in at today's template address as usual, and check that the drive is visible: `/dev/disk/by-label/cidata`, and `network-config` on it. Change `ipconfig0` while the clone is stopped, start it, and check the drive is regenerated with the new address.
4. Then also clone a **template** that has the drive (make a throwaway template from the clone). Check that the clone gets its own cloud-init volume, and that removing the clone removes it (`destroy-host` / `proxmox_vm_remove`).
5. Destroy the throwaway VMs and template.

### Phase 0 results (2026-12-18)

Run with the token, on throwaway VMs 900 (clone of 110, then a template), 901 (its full clone) and 902 (its linked clone), all on `vmbr0`. All three were destroyed afterwards; template 110 and every other VM were untouched. Nothing ran against agent-developer.

- **Privileges.** Every call answered 200: the clone, `ide0=local-lvm:cloudinit`, `citype=nocloud`, `ipconfig0`, `nameserver`, `searchdomain`, `cloudinit/dump`, start, shutdown, converting to a template, full and linked clones, and destroying with `purge`. **No change to the account.**
- **What Proxmox writes.** `network-config` is version 1 ([fixture](../../tests/fixtures/cloudinit/network-config.yaml)): one `physical` entry with `mac_address` and a `static` subnet (`address`, dotted `netmask`, `gateway`), and a `nameserver` entry with `address` and `search`. The card is called **`eth0`**, not `ens18`, so the guest has to match on the MAC (lower case, quoted). `user-data` sets the hostname, `manage_etc_hosts`, `package_upgrade` and the default user. The first-boot unit ignores all of it.
- **In the guest.** The drive is `/dev/sr0`, ISO 9660, labelled `cidata` (`/dev/disk/by-label/cidata`), holding `meta-data`, `network-config`, `user-data` and `vendor-data`. The MAC in `network-config` is `ens18`'s.
- **Regeneration.** `ipconfig0` changed while stopped shows up on the drive at the next start, with a new `instance-id`.
- **Clones.** A full clone and a linked clone of a template with the drive each get their own 4 MB `vm-<id>-cloudinit` volume, with the template's cloud-init settings (the deploy overwrites them before the first start). Destroying with `purge`, as `proxmox_vm_remove` does, removes it.
- **The guest has no YAML parser**: no PyYAML, `yq` or `jq`. The first-boot unit brings its own (`pkgs.python3.withPackages (ps: [ ps.pyyaml ])`) or parses this fixed format itself.
- **Correction: linked clones.** An earlier check said the project's VMs are full clones because their disks are named `vm-<id>-disk-0`. That is wrong on LVM-thin: linked clone 902's disk was `vm-902-disk-0` too, and the API shows no parent for either kind. Since `full_clone` defaults to false, most project VMs are probably linked clones of 110. **That doesn't block rebuilding 110 in place.** Proxmox destroyed template 900, base disk included, while 902 still existed. Afterwards 902 booted and its whole disk read back without error. LVM-thin clones don't depend on their template once made. The comment in `create-template.yaml` ("Proxmox refuses this while linked clones of the template still exist") is wrong for this storage and gets fixed in phase 1.

### When Proxmox is upgraded to 9

The cloud-init privileges are the same in PVE 9. Nothing here relies on `VM.Monitor`.

Unrelated, noticed while testing: `/nodes/com` shows only `Sys.Modify`, but the README's `NixlabNode` role has `Sys.Audit` as well. Worth checking separately.

## 2. Design

### 2.1 Where a new clone goes

net0 is always the VM's attach card (`vm.attach`): a router's WAN card on `vmbr0` at its `wan_ip`; every other host on its segment's bridge (LAN or DMZ) at its `ip`. So the deploy can put a new clone where it belongs before it ever boots:

| Host | net0 bridge | `ipconfig0` | Reached by the deploy |
|---|---|---|---|
| Home host | `vmbr0` | `ip`/prefix, home gateway | directly |
| Router | `vmbr0` | `wan_ip`/prefix, home gateway | directly (its LAN and DMZ cards are net1 and net2, configured by its role as today) |
| Isolated LAN or DMZ host | the network's bridge or DMZ bridge | `ip`/prefix, the router's address on that segment | through the router, which `placement.yml` already requires to answer before anything else |

The addresses, prefixes, gateways and nameservers are the ones `network.nix.j2` is given today (`vm.attach.*`), so the first-boot address and the deployed address can't disagree.

### 2.2 The template

[create-template.yaml](../../proxmox/scripts/create-template.yaml) adds a cloud-init drive and sets `citype: nocloud`. Proxmox copies the drive into every clone and regenerates it from the clone's own settings at each start.

[install-nix.yaml](../../proxmox/scripts/install-nix.yaml) writes the installed system's `configuration.nix`. Its static `template_ip` block is replaced by a first-boot unit (decision 1):

- **`nixlab-first-address.service`**, a oneshot in the template's configuration, before `network.target`. It is only in the template's system, so the first deploy's switch removes it. It has no "already deployed" check: a deploy interrupted after writing `network.nix` but before switching still boots on its cloud-init address. It mounts the `cidata` drive and reads `network-config`. It finds the entry whose `mac_address` is `ens18`'s, then applies the address, the default route and the nameserver with `ip` and `resolv.conf`. If the drive is missing or holds no entry for `ens18`, it logs why and does nothing, and the VM isn't reachable. The deploy's wait then fails with a message saying so (section 2.3).
- The parser is a short script with a unit test against the dump captured in phase 0. The guest has no YAML library, so the module runs it with `python3.withPackages (ps: [ ps.pyyaml ])`. It also sets `networking.useDHCP = false`.

The template no longer has an address after it is installed. `install-nix.yaml`'s second half connects to the installed system to verify it and convert it to a template. That works the same way: before rebooting into the installed system, the play sets the template VM's own `ipconfig0` to `template_ip` and connects there. The template build then tests the first-boot unit every time it runs.

The **installer ISO** ([installer/configuration.nix](../../installer/configuration.nix)) keeps its static `template_ip`. It only runs during the template build, on the template's VM (decision 3).

### 2.3 The deploy

[roles/proxmox_vm/tasks/main.yml](../../roles/proxmox_vm/tasks/main.yml), for a new clone, after the clone and before **Start the VM**:

1. **Put net0 on `vm.attach.bridge`.** Today the clone keeps the template's `vmbr0` until `switch.yml` moves it. The `proxmox_nic` task already used in `placement-try.yml` does this.
2. **Set the clone's cloud-init settings**: `ipconfig0`, `nameserver` and `searchdomain` (the network's domain on isolated networks). Use `community.proxmox.proxmox_kvm` with `update: true` (it has `ipconfig`, `nameservers`, `searchdomains`), or `api-set.yml`.
3. Then the existing hardware step and the start.

New role variables: `proxmox_vm_cloudinit` (`{ip, prefix_length, gateway, nameserver, searchdomain}` from `vm.attach`) and the attach bridge. `host_deploy` passes them.

[placement_candidates](../../plugins/filter/network_config.py): a new clone's only candidate becomes `(attach.ip, attach.bridge, via_router)` instead of `(template_ip, template_bridge)`. It keeps today's generous wait (delay 5, timeout 300), because the first boot is the slowest.

An **interrupted first deploy** needs nothing new. The VM is already on its attach bridge at its attach address, which is a candidate for every existing VM today (`attach["bridge"] == current_bridge`). The `(template_ip, current_bridge, 0, 20)` candidate stays only for clones made by the old template (decision 4).

[switch.yml](../../roles/nixos_base/tasks/switch.yml) doesn't change. For a new clone `connect.ip == final.ip`, so it takes the plain switch, which runs the application-settings health check, instead of the background switch and move. The move path stays for moving existing VMs between networks ([MOVE-HOST.md](completed/MOVE-HOST.md)).

[placement.yml](../../roles/nixos_base/tasks/placement.yml): "Forget the last clone's host key for `template_ip`" goes. "Forget old SSH host key for `final.ip`" on a new clone stays, because the new clone arrives at that address with the template's host key.

**Safety checks.** `identity.yml`'s MAC check is unchanged and now protects a real risk: something else may already sit on the declared address, such as an old VM that wasn't destroyed or a device on the home LAN. The deploy logs in, sees a different MAC and stops without changing anything, as it does today for `template_ip`. The failure message gains "the address in its network file is taken by another machine".

**If the clone doesn't answer**, the message names the likely causes in order: the first-boot unit found no cloud-init entry (check `cloudinit/dump` in Proxmox); on an isolated network, the router has no route to it; or the address is in use.

### 2.4 After the first deploy

`network.nix` holds the static address from then on, and the first-boot unit no longer runs (`/etc/nixos/network.nix` exists). The cloud-init settings in Proxmox could then go stale, for example after a host moves to another network. Decision 2 picks between keeping them in step with each deploy and removing them. [modules/network.nix.j2](../../modules/network.nix.j2) also sets `networking.useDHCP = false;`, so a deployed VM never takes a lease alongside its address.

Existing VMs have no cloud-init drive and don't need one. Nothing changes for them.

### 2.5 `template_ip`

It stays in `proxmox/vars.yaml` for the template build (installer ISO and installed template, decision 3). It stops being something a deploy uses:

- The validator check "ip … is the template's address" ([network_config.py](../../plugins/filter/network_config.py) `_Checker`, [ui_host.py](../../plugins/filter/ui_host.py) `ui_host_errors`) stays. Only the template build uses the address now, but a host on it would still collide during a rebuild. It is reworded to "the template build's address".
- `ui_host_places` and `ui-host.yaml` use the same clone-in-place flow as `host_deploy` (phase 4).

### 2.6 `serial: 1`

`deploy-network` still needs order (dependencies from [HOST-DEPENDENCIES.md](completed/HOST-DEPENDENCIES.md)), and on an isolated network the router must come first, so `serial: 1` stays. What changes is the reason in its comment and in [ARCHITECTURE.md](../ARCHITECTURE.md) decision 5: the template address no longer requires it. Running independent hosts in parallel is a separate change and is out of scope.

## 3. Alternatives considered

- **DHCP plus the QEMU guest agent**, the earlier version of this plan. The clone takes a lease from the home router on `vmbr0`, and the deploy asks Proxmox's agent API for it, then moves the clone. Rejected because it makes every first deploy depend on the home router's DHCP, which this project doesn't manage, and lets leases collide with hosts' static addresses. It also lets the token run commands in every guest through `agent/exec`, keeps every first deploy a move, and leaves the guest reporting its own address. The read-only test is kept for the record: the token can read `network-get-interfaces` (`VM.Monitor`). VM 100 answered with its MAC and lease.
- **NixOS's `services.cloud-init`** instead of a small unit. See decision 1.
- **DHCP reservations by MAC** on the home router: outside the project's control, and no help on isolated networks.

## 4. What changes, by file

| File | Change |
|---|---|
| `proxmox/scripts/create-template.yaml` | A cloud-init drive and `citype: nocloud` on the template VM. |
| `proxmox/scripts/install-nix.yaml` | Installed `configuration.nix`: the first-boot unit in place of the static address. Set the template VM's own `ipconfig0` to `template_ip` before booting the installed system. |
| `proxmox/vars.yaml` | `template_cloudinit_storage` (default `local-lvm`). Comment on `template_ip`: template build only. |
| `modules/network.nix.j2` | `networking.useDHCP = false`. |
| Template first-boot unit and parser (decision 1) | New, with its unit test. |
| `roles/proxmox_vm/tasks/main.yml`, `defaults/main.yml` | For a new clone: net0 onto the attach bridge, cloud-init settings, then start. Per decision 2, keep cloud-init in step on later deploys or remove it. |
| `roles/host_deploy/tasks/main.yml` | Pass the cloud-init settings and attach bridge. |
| `roles/nixos_base/tasks/placement.yml` | No more `template_ip` host-key forgetting. Failure message names the cloud-init causes. |
| `roles/nixos_base/tasks/identity.yml` | Failure message also covers an address taken by another machine. |
| `plugins/filter/network_config.py` | `placement_candidates`: a new clone at its attach address; old-template fallback per decision 4. Reworded template-address check. |
| `plugins/filter/ui_host.py`, `playbooks/ui-host.yaml` | Same for the UI machine's first setup. |
| `tests/` | The parser against the phase-0 dump; `placement_candidates` for new, interrupted and old-template clones; `ui_host_places`. |
| `README.md` | Permission table: what the cloud-init privileges are for. |
| `docs/ARCHITECTURE.md` | Decisions 3 (IP allocation: clones start on their own address through cloud-init), 5 (why `serial: 1`), 10 (identity). |
| `roles/nixos_base` README, `MOVING-HOSTS.md` | Where a new clone is looked for. |

## 5. Rolling it out

1. Phase 0 on throwaway VMs.
2. Land phases 1–3 together. A new template without the deploy change would boot clones without an address, and the reverse would wait at an address the old template never takes.
3. Rebuild the template (`bootstrap.sh --force`, or decision 5's alternative).
4. Deploy a throwaway copy of `networks/examples/test.yaml`: a router on `vmbr0`, then hosts on the isolated bridge, each starting on its final bridge. Deploy twice; the second run should change nothing important. Then run `verify-network.yaml`.
5. Redeploy one existing home host. Check that nothing moves and its `network.nix` now has `useDHCP = false`.

## 6. Decisions

All five were taken as recommended (2026-12-18): a small first-boot unit; `ipconfig0` kept in step on every deploy; the installer keeps `template_ip`; the old-template fallback stays for one release; the template is rebuilt in place.

1. **What reads the cloud-init drive in the guest?** Recommended: **a small first-boot unit** that applies only the address, and only before the first deploy. It is a few lines, it can't touch users, SSH keys or hostnames, and it stops mattering once `network.nix` exists. The alternative is NixOS's `services.cloud-init` with `network.enable`. It is the standard tool, but it is a large Python service built around systemd-networkd, while the deployed VMs use scripted networking. It also manages users and host keys, which `nixos_base` and `identity.yml` already own, so it would have to be turned off again by the first deploy.
2. **Cloud-init settings after the first deploy.** Recommended: **keep `ipconfig0` in step with `vm.attach` on every deploy.** It is one cheap API call, and Proxmox's UI then always shows the VM's real address and gateway. It also makes a rebuilt or restored VM come up in the right place. The alternative removes the cloud-init drive after the first successful switch. That is tidier, but the address is then only in the VM's notes.
3. **Does the installer ISO keep `template_ip`?** Recommended: **yes**. It is only up during a template build, and giving it cloud-init support means changing the ISO build. The alternative is a cloud-init address for the installer too, which removes `template_ip` from every file except the template build's vars.
4. **Clones from the old template, interrupted on `template_ip`.** Recommended: **keep `(template_ip, template_bridge)` as a last candidate** for one release, then remove it. Today none exists (every project VM has a recorded address), so dropping it at once is also reasonable.
5. **Rebuild the template in place, or build it under a new ID and switch `template_vm_id`?** Recommended: **in place** (`bootstrap.sh --force`). On LVM-thin, linked clones survive their template being destroyed (phase 0). A new ID gives a rollback but leaves two templates to manage.

## 7. Phases

- **Phase 0: the account and cloud-init.** Section 1's steps on throwaway VMs, after asking. No code changes. Keep the `cloudinit/dump` output as a test fixture. If a privilege is missing, update the README's `pveum` steps and the token first.
- **Phase 1: the template.** `create-template.yaml`, `install-nix.yaml`, the first-boot unit and its parser test. Build a new template, but don't deploy from it until phase 2 lands.
- **Phase 2: the deploy.** `proxmox_vm` (bridge and cloud-init before the first start), `host_deploy`, `placement_candidates`, `placement.yml`, with tests.
- **Phase 3: the static side.** `network.nix.j2`, the template-address check's wording, decision 2's later-deploy behaviour.
- **Phase 4: the UI machine.** `ui_host_places` and `ui-host.yaml`.
- **Phase 5: docs and rollout.** ARCHITECTURE decisions 3, 5 and 10, README, `MOVING-HOSTS.md`, the `nixos_base` README. Then section 5's rollout.

## 8. Tests

- First-boot parser: the phase-0 dump; a config whose MAC isn't `ens18`'s; no nameserver; a missing drive (does nothing, says why).
- `placement_candidates`: a new clone gets only `(attach.ip, attach.bridge, via_router)`, through the router on an isolated network; an interrupted first deploy is found at its attach address; the old-template fallback per decision 4; the existing-VM cases are unchanged.
- `proxmox_vm` settings: the `ipconfig0` string for a home host, a router (`wan_ip`), an isolated LAN host and a DMZ host.
- `ui_host_places`: the same for the UI machine.
- By hand (after asking): section 5, steps 4 and 5.
