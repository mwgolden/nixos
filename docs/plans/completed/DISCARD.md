# Plan: give freed disk space back to the thin pool (discard=on)

Every VM disk is a thin volume in `local-lvm` (`lvmthin`, `disk_storage` in [proxmox/defaults.yaml](../../../proxmox/defaults.yaml)). A block the guest writes is allocated in the pool, and stays allocated after the file is deleted: the pool only learns a block is free when the guest sends a TRIM (UNMAP) and the disk passes it on. No disk has `discard=on` today, so nothing is ever given back. A swap file (`swap:`, [completed/SWAP.md](SWAP.md)) that is removed, a Nix store that is garbage-collected, or a data disk that was full once all keep their peak size in the pool until the VM is destroyed.

The guest side is already there: NixOS turns `services.fstrim` on by default (weekly), so every VM already sends TRIM and every disk ignores it. This plan sets `discard=on` on each VM's disks, so those TRIMs reach the pool.

**Done (2026-12-31).** Every story is built, and the live check (DC3.1) passed on a throwaway network. The decisions in section 5 were taken as recommended on 2026-12-31.

## Progress

- DC1.1 (2026-12-31): `proxmox_disk_discard_changes` (each slot's own drive with `discard=on`, only `scsi0` to `scsi8`, nothing sent when a drive names no volume or the VM is a template), `proxmox_disk_volumes`, and `proxmox_hardware_state(disks=…)` reporting `scsi0 discard ignore -> on` as waiting (`ignore` is Proxmox's default). Decision 1 is (a), so there's no key. Tests in `tests/test_discard.py`.
- DC1.2 (2026-12-31): `hardware.yml` is now included on every deploy (it was only when a CPU type, cores or memory was set), with `proxmox_vm_hardware_disks`: `scsi0` and the data disks not marked `remove`. It refuses before sending anything when a drive has a problem, sends the disks' changes in the same request as the others, and afterwards checks each slot is on the volume it had and has `discard=on` next. The 403 message names `VM.Config.Disk`. `data-disk.yml` adds disks with `discard: "on"`, and `create-template.yaml`'s `scsi0` ends `,discard=on`. `--syntax-check` passes on `deploy-host`, `deploy-network`, `ui-host` and `create-template`, and the expressions were run through Ansible with a sample `/pending`.
- DC1.3 (2026-12-31): `services.fstrim.enable = true;` in `common.nix`, with a comment. `check-eval` passes on both templates, and the webserver stub evaluates to the same derivation as on `main` on both (`kwhvi33q…` on 26.05, `qwxnbxjf…` on 26.11), so 26.11's default is `true` too and no system changes.
- DC2.1 (2026-12-31): `networks/README.md` has the Freed space section under Data disks, and the CPU and Swap sections link to it; the root `README.md` a paragraph on changes that wait for a restart; `roles/README.md` the `proxmox_vm` row; the `nixos-module` skill a TRIM rule. `proxmox/README.md` is empty, so the template's `scsi0` isn't documented there: the `create-template.yaml` comment says it.
- DC3.1 (2026-12-31): live check on a throwaway `test` network (router 901, workstation `test-ws` 902 with a 10 GB data disk at `/data`), deployed first from `main`. `fstrim.timer` was already active there. Every step passed:
  0. Not run as a command: there's no shell on `com` from here. Step 3 shows the pool passes discards through, which is what `passdown` means.
  1. From this branch, without a restart: `scsi0` and `scsi1` had `discard=on` pending on the same volumes, the deploy reported both, the VM kept running, the system path didn't change, and a file on `/data` kept its checksum.
  2. With `-e proxmox_vm_restart=true`: nothing was sent again (it was already pending), the VM was shut down and started, both disks had `discard=on` with nothing pending, and the guest's `lsblk -D` showed a 4K discard granularity.
  3. 4 GB written to `/data` and 2 GB to `/var/tmp` took `local-lvm` from 185472 to 191691 MiB used; after deleting them and `systemctl start fstrim.service`, it was 185472 again. The other files were intact.
  4. A second data disk at `/data2` was added with `discard=on`, hot-plugged with nothing pending.
  5. A redeploy changed nothing in Proxmox and made no new generation.

  One fix from it: the waiting message read "…ignore -> on on the next stop and start"; it now says "…, waiting for the VM's next stop and start". The network, its bridge, its volumes and the test file were removed afterwards.

## 1. What exists

| Area | Today | Gap |
|---|---|---|
| Template | [create-template.yaml:99](../../../proxmox/scripts/create-template.yaml#L99) makes `scsi0` as `<storage>:<size>,format=raw`. VM 9011's is `local-lvm:base-9011-disk-0,size=20G`. A linked clone copies these options. | No `discard`. |
| OS disk of a clone | `proxmox_vm` clones the template and never touches `scsi0` again ([main.yml:77](../../../roles/proxmox_vm/tasks/main.yml#L77)). | Every existing clone's `scsi0` has no `discard`. |
| Data disks | `proxmox_vm/tasks/data-disk.yml` adds each with `community.proxmox.proxmox_disk` (slot, serial, size, storage), and grows it. | No `discard`, and nothing changes the options of a disk that exists. |
| Hardware changes | `hardware.yml` and `proxmox_hardware_state` compare `cpu`, `cores` and `memory` from `/pending`, send what differs, report what waits for a stop and start, and apply it with `-e proxmox_vm_restart=true` ([networks/README.md](../../../networks/README.md#cpu-type-cores-and-memory)). `deploy-network.yaml` lists every VM still waiting. | Disk options aren't part of it. |
| Guest | NixOS 26.05's `fstrim.nix`: `services.fstrim.enable` defaults to `true`, `interval` to `weekly`. util-linux's `fstrim.service` trims every mounted filesystem that supports it. Nothing in `modules/` sets it. | Correct already, but implicit, and 26.11 hasn't been checked. |
| Pool | `local-lvm` is LVM-thin. Its `discards` mode is `passdown` unless someone changed it. | Not checked on `com`. |

**What Proxmox does with the change** (qemu-server `vmconfig_update_disk`): `discard` is in the list of options that can't be hot-applied, with `aio`, `iothread`, `cache`, `ssd` and `ro`. On a running VM, a changed `discard` on the same volume goes into the pending config and applies at the next stop and start. It doesn't unplug the disk. A stopped VM takes it at once.

## 2. The network file

Nothing new: every disk gets `discard=on` (decision 1).

## 3. Design

### 3.1 New clones and new templates

- `create-template.yaml` writes `scsi0` as `<storage>:<size>,format=raw,discard=on`, so a template built after this has it and its clones copy it.
- `data-disk.yml` passes `discard: "on"` to `proxmox_disk` when it adds a disk.
- A new clone of an older template gets `discard=on` on `scsi0` from 3.2 before its first start, when Proxmox applies it at once.

### 3.2 Existing disks: one more kind of waiting hardware change

A new filter, `proxmox_disk_option_changes(config, pending, slots)`, reads `scsi0` and each data slot in use (`scsi1` to `scsi8`, the ones the data disk checks already know) from `/pending`, and returns the new value for each disk whose next value lacks `discard=on`.

- **It only rewrites the option.** The new value is the disk's own string with `discard=on` added or set, so the volume, serial, size and every other option stay as they are. If the string has no volume (`<storage>:<volume>`), or names a size-only form such as `local-lvm:20` (which would make a new disk), it returns nothing and the deploy stops with a message, rather than send it.
- **It never touches** the cloud-init drive, a CD-ROM, `unused*` entries, a template VM, or an untagged VM (the same rules as DATA-DISK.md 3.10).
- **The change is sent in the request `hardware.yml` already makes**, and reported the same way: `scsi0 discard ignore -> on` joins `cores 2 -> 4` in "…, waiting for the VM's next stop and start", in the list at the end of `deploy-network.yaml`, and under `-e proxmox_vm_restart=true`. A deploy never restarts a VM for it unless asked.
- After it's sent, the deploy reads `/pending` again and checks the volume of each changed slot is the same as before. If not, it stops and says what Proxmox has.
- A refusal (403) names `VM.Config.Disk`, as the hardware refusal names `VM.Config.CPU`.

A VM that is stopped and started for any reason (a hardware change, a data disk mount move, a node reboot) picks it up. One deploy per network with `-e proxmox_vm_restart=true` applies it everywhere at a time you choose.

### 3.3 The guest

- `modules/common.nix` sets `services.fstrim.enable = true;` with a comment, so it doesn't depend on a release's default. On 26.05 the system is the same; `check-eval` shows it on 26.11 too, and if 26.11's default is the same the derivation doesn't change there either.
- No `discard` mount option: online discard on every delete costs I/O, and the weekly timer does the same work in one pass.
- No trim in the deploy. The first weekly run after the restart gives back everything freed since the clone was made. `sudo systemctl start fstrim.service` does it at once; the docs say so.

### 3.4 What it doesn't change

- **No data is deleted.** TRIM only covers blocks the filesystem already holds as free. Files, volume sizes and attachments stay. `remove-data-disk` with `keep_volume=true` and destroy's kept volumes are Proxmox operations TRIM can't reach, and a detached volume has no guest to send one.
- **The template's base image** is read-only; a clone's TRIM frees only the clone's own blocks.
- **Snapshots** (`move-host`'s rollback snapshot) keep the blocks they refer to.
- **The cost:** a deleted file can't be undeleted once the timer has run. Backups (`openbao-backup`, a service's own) are the way back, not the free blocks.

## 4. Docs

- `networks/README.md`: in the "CPU type, cores and memory" section, `discard` as a waiting change; under Data disks, a "Freed space goes back to the pool" section (both disks, the manual `fstrim`, what isn't touched, the undelete cost, existing VMs); in Swap, a removed file's space.
- `README.md`: one line in the deploy section on rolling it out with `-e proxmox_vm_restart=true`.
- `roles/README.md` and the `proxmox_vm` row: the new filter and what it may change.
- `.claude/skills/nixos-module/SKILL.md`: `services.fstrim` is set in `common.nix`; roles don't change it.

## 5. Decisions

All taken as recommended on 2026-12-31.

1. **Which disks.** (a) Every disk, OS and data, no key. (b) The OS disk only; data disks keep today's behaviour. (c) Every disk, with `discard: false` on a data disk to opt out. **Taken: (a).** The space the pool gets back is mostly on data disks (databases, object stores, build caches), undelete on ext4 is unreliable anyway, and the weekly timer leaves a week to notice. Take (c) if any disk holds data where a file-recovery tool is the only way back.
2. **Existing VMs get it only on a stop and start, never by a forced restart.** Taken. It follows the hardware changes: a deploy for another reason shouldn't take a service down.
3. **`services.fstrim.enable = true` set explicitly in `common.nix`.** Taken. It keeps the behaviour on releases whose default changes, and costs nothing where the default is the same.
4. **No `ssd=1`.** Taken. It only tells the guest the disk isn't rotational; TRIM works without it on virtio-scsi.
5. **No trim run by the deploy.** Taken. The timer does it within a week; a deploy that trims a large data disk would be slow for no reason.

## 6. Tests

- `tests/test_discard.py`: `proxmox_disk_option_changes` for `scsi0` with and without `discard`, with `discard=ignore`, with a pending value already `on` (nothing sent), a data disk with serial and size, the cloud-init drive and CD-ROM left alone, `unused0` left alone, a slot not in use left alone, a template and an untagged VM refused, and a size-only string refused.
- `proxmox_hardware_state` reports `scsi0 discard -> on` as pending; `host_deploy`'s message and `deploy-network`'s list include it.
- `create-template.yaml`'s `scsi0` string and `data-disk.yml`'s `discard` are checked by a test that reads the YAML.
- `scripts/check-eval.sh` on both templates: the webserver stub's derivation is the same as on `main`.

## 7. Stories

| ID | Story | Done when |
|---|---|---|
| DC1.1 | **The filter.** `proxmox_disk_option_changes`, and `proxmox_hardware_state` reporting disk options. | Tests in `tests/test_discard.py` pass. |
| DC1.2 | **The deploy.** `hardware.yml` sends the disk changes with the others, reads `/pending` again and checks each volume is unchanged; the 403 message names `VM.Config.Disk`; `data-disk.yml` adds new disks with `discard=on`; `create-template.yaml`'s `scsi0` has it. | `--syntax-check` passes on `deploy-host`, `deploy-network`, `ui-host` and `create-template`. The suite passes. |
| DC1.3 | **The guest.** `services.fstrim.enable = true` in `common.nix`. | `check-eval` passes on every template, and the webserver stub is the same derivation as on `main`. |
| DC2.1 | **Docs**, as in section 4. | The docs match the code. |
| DC3.1 | **Live check** on a throwaway `test` network (router 901, workstation 902 with a 10 GB data disk at `/data`). Needs your OK first. (0) On `com`, `lvs -o name,discards pve/data` says `passdown`; read-only, or ask you to run it. (1) Deployed from `main`, then from this branch without a restart: `scsi0` and `scsi1` show `discard=on` as pending, the deploy says so, the VM keeps running and `/data` keeps its files. (2) With `-e proxmox_vm_restart=true`: applied, nothing pending, same volumes. (3) Write 4 GB to `/data` and 2 GB to `/`, delete them, run `fstrim -av`: the pool's used space (`/nodes/com/storage/local-lvm/status`) drops by about 6 GB, and the other files are intact. (4) A new data disk is added with `discard=on`. (5) Redeploying changes nothing. Then the network is destroyed, before committing. Nothing runs against agent-developer (VMs 301 to 310). | Each step behaves as described, and cleanup is done. |

Rolling it out to the real networks is not a story: deploy each with `-e proxmox_vm_restart=true` when a short restart of each VM suits you.
