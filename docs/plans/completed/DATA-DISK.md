# Plan: data disks on any host, mounted where you choose

Only 13 host types use a data disk today. Each one mounts its disk at a fixed path in its own `configuration.nix`. Any other type, a workstation for example, accepts `data_disk:` in its network file and gets the disk attached as `scsi1`. Nothing formats it and nothing mounts it. No host can have more than one data disk.

This plan makes five changes:

- **Every type** can have data disks.
- **A host can have several**, listed under `data_disks:`.
- **Each disk's `mount`** can say where it is mounted.
- **Types that already use a disk** keep today's path as the default for their first disk, so their network files and deployed VMs don't change.
- **A data disk can be removed** by marking it in the network file and running a playbook that asks for confirmation. The OS disk, which a linked clone shares with its template, can never be removed this way, and neither can the disk a service keeps its data on.

**Done (2026-12-29) and moved to completed.** Every story is built, and the live check (D5.1) passed on a throwaway network. Every decision in section 5 was taken on 2026-12-29.

## Progress

- D1.1 (2026-12-29): `data_disks:` and `mount` in the model and checks; `vm.data_disks`, with `vm.data_disk` as the first disk. Tests in `tests/test_data_disk.py`.
- D1.2 (2026-12-29): `proxmox_vm` takes `proxmox_vm_data_disks` (the UI host's single `proxmox_vm_data_disk` still works), checks the slots with `proxmox_data_disk_slots` before touching any disk, and adds or grows each disk on its slot. The slot check already refuses a disk marked `remove: true` that is still attached (part of D2.2).
- D1.3 (2026-12-29): `nixos_base` formats every disk and writes `/etc/nixos/data-disk.nix` (`modules/data-disk.nix.j2`, from the `data_disk_mounts` filter), which `common.nix` imports. The 13 roles no longer mount their disk or pass its serial. A `findmnt` check follows the switch. The UI host, the template installer, `check-template` and `check-eval` write `data-disk.nix` too. `check-eval` of the 13 types (and workstation) on 26.05 and 26.11 gives the same 28 system derivations before and after, so existing hosts build the same system.
- D1.4 (2026-12-29): a service's disk with its own `mount` is mounted there and bind-mounted onto the service's path, with `x-systemd.requires-mounts-for`; the check after the switch looks at both. `eval.yaml`'s postgres host mounts its disk at `/srv/pg`, and evaluates on 26.05 and 26.11.
- D1.5 (2026-12-29): every disk no service uses is mounted at its `mount` (the first at `/data` by default), on any type. A workstation passes `nixos_base_data_disk_owner`, and a oneshot unit gives its user each such mount point. `eval.yaml` has a second postgres disk and two workstation disks; both evaluate on 26.05 and 26.11.
- D2.1 (2026-12-29): the deploy records each disk's mount in the VM's notes (`nixlab-data-disks:`) after its check. `proxmox_vm` compares the record with the file before any disk changes, and refuses a moved mount, or a reordered list, without `-e nixos_base_data_disk_move=true`. With the flag, `nixos_base` switches with `boot` and restarts the VM. This differs from the plan's `findmnt` over SSH, because the deploy only finds the VM after `proxmox_vm` (3.6).
- D2.2 (2026-12-29): `remove: true` is checked (D1.1), keeps its slot, and is never attached (D1.2), formatted or mounted (D1.3), or recorded (D2.1). The deploy stops while its disk is still attached (D1.2). `MarkedForRemoval` in `tests/test_data_disk.py` follows one marked disk through each step.
- D2.3 (2026-12-29): `playbooks/remove-data-disk.yaml` and `proxmox_data_disk_removable`. The steps of 3.10, each play only after the one before it succeeded. `switch.yml`'s pin steps are now `nixos_base/tasks/pin.yml` and its mount check `data-disk-check.yml`, which the playbook includes too.
- D3.1 (2026-12-29): `/api/schema` has `data_disk_mounts`, `data_disk_default_mount` and `data_disks_max`. The host form edits the disks as rows (short form for one; Mark for removal on all but the service's disk; Delete entry on the last), the palette offers a disk to every type, and the hardware data is `data_disks`. **Remove data disks…** (menu and panel) starts the admin-only `remove-data-disk` run with the typed host name and an option to keep the volumes; **Move data disk mounts** passes `nixos_base_data_disk_move` to deploys. The diagram docs list each disk with its mount. One difference from 3.9: the form can't see Proxmox, so Delete entry is offered on the last row whatever its slot holds, and says the deploy stops if a disk it no longer lists is attached.
- D4.1 (2026-12-29): `networks/README.md` has the `data_disk` and `data_disks` rows, a Data disks section (with Moving a mount and Removing a disk) and the checks. Each of the 13 role READMEs says where its disk goes, that it can grow but not be removed, and how to mount it elsewhere; the workstation's has its own section (D1.5). The root README, `ui/README.md`, `roles/README.md`, `docs/ARCHITECTURE.md` and the `host-types` and `nixos-module` skills are up to date.
- D5.1 (2026-12-29): live check on a throwaway `test` network (router 901, postgres `test-db` 902, workstation `test-ws` 903), deployed first from `main` so `test-db` started as an existing host. Every step passed:
  1. Redeploying `test-db` from this branch kept the same system path (`/run/current-system`); only `/etc/nixos` changed (`data-disk.nix` added, the mount gone from `configuration.nix`, the import in `common.nix`).
  2. `test-ws` with disks at `/data` and `/data-archive`: both mounted by serial and owned by `dev`, who can write to them.
  3. A second `test-db` disk at `/srv/backups` was added, formatted and mounted, owned by root.
  4. The first mount changed to `/srv/pg`: refused without the flag; with it, the VM restarted with the disk at `/srv/pg` bound onto `/var/lib/postgresql`, PostgreSQL running and a test row intact. The kernel's letters for the two disks swapped across the restart; the mounts go by serial, so nothing noticed. `findmnt --source` matches the disk for a bind mount.
  5. The two entries swapped, both larger: the mount check stopped the deploy, naming both disks, and Proxmox kept 10 GB and 4 GB.
  6. The second workstation entry deleted: the slot check stopped the deploy.
  7. `remove: true` on the postgres service disk: validation refused it.
  8. `remove: true` on the second workstation disk: the deploy refused while it was attached. `remove-data-disk` with `keep_volume=true` left it as `unused0`, unmounted, with the notes updated. Without the flag on `/srv/backups`, the volume was deleted and PostgreSQL kept running from its own disk. Deploys with the marked entries then passed.
  9. On 903's real config, the removal check refused a `scsi0` entry and a volume backed by `base-9011-disk-0`.

  Two bugs found and fixed: the restart used Ansible's `reboot` without `search_paths` (NixOS has no `/sbin/shutdown`), and `proxmox_vm` read the notes from `proxmox_vm_existing.description` rather than `.config.description`, so every deploy fell back to the record of a VM deployed before this plan. Both have tests in `tests/test_data_disk.py`. The network, its bridge and its volumes were destroyed afterwards.

## 1. What exists

| Area | Today | Gap |
|---|---|---|
| Network file | `data_disk: {size_gb, storage}`. Required for the types in `DATA_DISK_TYPES` ([network_config.py:183](../../../plugins/filter/network_config.py#L183)). Accepted, and only shape-checked, on any other type. | One disk. No `mount`. Accepted on types that ignore it. |
| VM model | `vm.data_disk = {serial: "<type>-data", size_gb, storage}` ([network_config.py:4132](../../../plugins/filter/network_config.py#L4132)). Read for sizes by the postgres, nats and garage defaults, and by the gitea_runner tasks. | One disk. No mount path. |
| [proxmox_vm](../../../roles/proxmox_vm/tasks/data-disk.yml) | `proxmox_vm_data_disk` is attached as `scsi1` with that serial, and grown but never shrunk. The UI host's playbook uses it too ([ui-host.yaml:259](../../../playbooks/ui-host.yaml#L259)). `scsi0` is the OS disk cloned from the template. A linked clone (`full_clone: false`) shares its base image. | Only `scsi1`. A data disk can't be removed except by destroying the VM ([destroy-host.yaml](../../../playbooks/destroy-host.yaml)). |
| [nixos_base](../../../roles/nixos_base/tasks/main.yml) | Formats the disk as ext4 when a role passes `nixos_base_data_disk_serial`. | Only roles that pass the serial get a formatted disk. Only one disk. |
| Each role's Nix | `fileSystems."<path>"` with `nofail`. The service `requires` the `var-lib-….mount` unit, or uses `RequiresMountsFor`. | The path is hard-coded, once per role. |
| Web UI | `data_disk.size_gb` and `data_disk.storage` in the host form ([forms.tsx:614](../../../ui/web/src/forms.tsx#L614)). The palette asks for a disk only for `data_disk_types`. Cards show `data N GB` (`data_disk_gb`). | One disk. No mount field. No disk offered on other types. |
| Diagram docs | `network_diagram.py` writes the column "N GB on storage". | One disk. No mount shown. |
| Other readers of `data_disk` | `network_move.py` copies it when a host moves. `install/home_core.py` sets its storage. `ui_host.py` has its own `data_disk` for the UI machine. | They know only `data_disk`. |

Today's paths, which become the defaults for a type's first disk:

| Type | Mount | Service tied to it by |
|---|---|---|
| postgres | `/var/lib/postgresql` | `requires var-lib-postgresql.mount` |
| gitea | `/var/lib/gitea` | `requires var-lib-gitea.mount` (and `gitea-data-dirs`) |
| garage | `/var/lib/garage` | `requires var-lib-garage.mount` (and `garage-data-dirs`) |
| nats | `/var/lib/nats` | `requires var-lib-nats.mount` |
| openbao | `/var/lib/openbao` | `requires var-lib-openbao.mount` |
| monitoring | `/var/lib/monitoring` | `requires var-lib-monitoring.mount` |
| k3s_server, k3s_agent | `/var/lib/rancher` | `RequiresMountsFor` in `k3s.nix` |
| jupyter | `/var/lib/private` | `RequiresMountsFor` in `jupyter.nix.j2` |
| spark_worker | `/var/lib/spark` | `RequiresMountsFor` in `spark.nix` |
| rabbitmq | `/var/lib/rabbitmq` | `RequiresMountsFor` in `rabbitmq.nix.j2` |
| kafka | `/var/lib/kafka` | `RequiresMountsFor` in `kafka.nix.j2` |
| gitea_runner (optional disk) | `/var/lib/docker` | `requires var-lib-docker.mount` |

## 2. The network file

```yaml
hosts:
  - name: db
    type: postgres
    data_disk: {size_gb: 100, storage: local-lvm}          # mounted at /var/lib/postgresql, as today

  - name: db2
    type: postgres
    data_disks:
      - {size_gb: 100, storage: local-lvm, mount: /srv/pg}  # the service's disk
      - {size_gb: 500, storage: bulk, mount: /srv/backups}

  - name: dev
    type: workstation
    data_disks:
      - {size_gb: 200, storage: local-lvm}                  # mounted at /data
      - {size_gb: 1000, storage: bulk, mount: /archive}

  - name: dev2
    type: workstation
    data_disks:
      - {size_gb: 200, storage: local-lvm}
      - {size_gb: 300, storage: bulk, mount: /scratch, remove: true}   # being removed, or removed (3.10)
      - {size_gb: 1000, storage: bulk, mount: /archive}
```

- **`data_disk:` is shorthand for a list of one.** Existing network files keep working unchanged. A host may have `data_disk:` or `data_disks:`, but not both.
- **A list holds 1 to 8 disks.** They are attached as `scsi1` to `scsi8`, in list order.
- **The first disk is the service's disk** on a type in the table above. Its `mount` defaults to the type's path. On any other type, the first disk defaults to `/data`.
- **Every disk after the first needs a `mount`.** There's no sensible default for the second disk of a postgres host.
- **A type that keeps its data on the disk still finds it at its usual path.** When the first disk's `mount` differs from the type's default, the disk is mounted at `mount` and bind-mounted onto the default path (3.4).
- **The list only grows at the end.** A disk's identity is its position (3.2). Entries can be appended, and their sizes can grow. The deploy refuses a reordered list, which is caught by the mount check before Proxmox is touched (3.6). It also refuses an entry deleted from the file while its disk is still attached (3.3).
- **A disk is removed with `remove: true`, not by deleting its entry.** The entry keeps its place, so the disks after it keep their slots. Once the removal playbook has run (3.10), the entry stays as a placeholder. A trailing placeholder may be deleted from the file. A later entry can reuse a placeholder's slot: replace the placeholder with the new disk.
- **Types that require a disk still require at least one.** `DATA_DISK_TYPES` keeps its meaning.

## 3. Design

### 3.1 One table of defaults

`DATA_DISK_MOUNTS` in `network_config.py` maps each type in the table above to its path. `DATA_DISK_TYPES` remains as the subset that needs a disk, which is every entry except `gitea_runner`. `GENERIC_DATA_DISK_MOUNT = "/data"` covers the first disk of the other types. A new host type that keeps data on a disk adds a single entry here, and its role no longer mounts anything itself.

### 3.2 The VM model and serials

`vm.data_disks` is the list, with one entry per disk:

```python
{"slot": "scsi2", "serial": "postgres-data2", "size_gb": 500, "storage": "bulk",
 "mount": "/srv/backups", "service_path": "", "remove": False}
```

An entry with `remove: true` keeps its slot and serial, so the removal playbook knows which disk it means. Nothing attaches, grows, formats or mounts it.

- **The first disk** is `scsi1` with serial `<type>-data`, as today, so deployed disks keep their identity. Its `service_path` is the type's default path, or `""` for a type that doesn't keep its data on the disk.
- **Disk *n* (2 to 8)** is `scsi<n>` with serial `<type>-data<n>`. Each later disk has `service_path: ""`.
- **Serials fit Proxmox's 20-byte limit.** The longest is `gitea_runner-data8` (18 bytes).
- **`vm.data_disk` stays,** as the first disk, or `{}` when there's none. The roles that read its `size_gb` (postgres, nats, garage, gitea_runner) don't change. Size is still the service disk's size.

### 3.3 Proxmox: one slot per disk

`proxmox_vm` takes `proxmox_vm_data_disks`, a list. `proxmox_vm_data_disk` (a single mapping) is still accepted and treated as a list of one, so the UI host's playbook doesn't change. `data-disk.yml` runs once per disk on its slot: it adds the disk, or grows it, and refuses to shrink it as today.

Before it changes anything, it checks the VM's existing `scsi1` to `scsi8`:

- **A slot in the list holds a disk with a different serial:** the deploy stops. This happens when the template already uses the slot. The message names the slot, the serial found there and the serial wanted.
- **A slot past the end of the list holds a `<type>-data<n>` disk:** the deploy stops. The entry was deleted from the file while its disk is still attached. The message says to put the entry back with `remove: true` and run the removal playbook (3.10).
- **An entry has `remove: true` and its slot still holds its disk:** the deploy stops before anything changes, naming the playbook. A normal deploy never removes a disk, because removing one deletes data (decision 11).
- **An entry has `remove: true` and its slot is empty:** nothing to do. The entry is a placeholder.
- **`scsi0` and the cloud-init drive are never looked at.** The checks only read `scsi1` to `scsi8`.

These checks are a filter, `proxmox_data_disk_slots`, so they can be tested without Proxmox.

**The slot checks can't see a reordered list.** Serials follow position, so after two entries are swapped, each slot still finds the serial it expects. What changes is the size, storage and mount each slot is given. The mount check in 3.6 catches this, because it runs first: a disk is never grown, and never attached, for a list that has been reordered.

### 3.4 nixos_base owns the mounts

`nixos_base` reads `vm.data_disks` itself instead of taking `nixos_base_data_disk_serial` from each role:

- It formats every disk as it does today, by serial, and never formats a disk that already has a filesystem. Entries with `remove: true` are skipped.
- It writes `/etc/nixos/data-disk.nix` from a new `modules/data-disk.nix.j2`. `common.nix` imports it next to `app-settings.nix` and the others. Without disks, the file is `{ }`.
- The 13 roles drop their `fileSystems` block and their `nixos_base_data_disk_serial` line. Each service's `requires` and `RequiresMountsFor` stay as they are, because the unit names don't change.

With the default mount, the first disk's entry sets exactly the option values the role set before:

```nix
fileSystems."/var/lib/postgresql" = {
  device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_postgres-data";
  fsType = "ext4";
  options = [ "nofail" ];
};
```

The system that gets built is therefore identical, and redeploying an existing host changes only the files in `/etc/nixos`.

**A different mount for the service's disk:**

```nix
fileSystems."/srv/pg" = {
  device = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_postgres-data";
  fsType = "ext4";
  options = [ "nofail" ];
};
fileSystems."/var/lib/postgresql" = {
  device = "/srv/pg";
  fsType = "none";
  options = [ "bind" "nofail" "x-systemd.requires-mounts-for=/srv/pg" ];
};
```

- **The service is unchanged.** `var-lib-postgresql.mount` still exists, and the service requires it as before.
- **A missing disk still stops the service.** Without `x-systemd.requires-mounts-for`, the bind mount would cover an empty `/srv/pg` on the root disk and the service would write there. With it, the bind mount fails when the disk mount fails, so the service fails too, which is today's behaviour.
- **No data moves.** The disk's root is the service's folder in both layouts, so changing `mount` on a host that is already deployed leaves the data in place (3.6).

### 3.5 Disks no service uses

This covers every disk on a type that doesn't keep its data on a disk, and every disk after the first on a type that does. Each one is mounted at its `mount` with `nofail`. No service depends on it. The mount point is owned by root with mode 0755. On a workstation, the workstation's user owns it (decision 4), set after the mount by a oneshot unit like `gitea-data-dirs`.

### 3.6 Changing a mount on a deployed VM

For a VM that already exists, `proxmox_vm` runs this check before it attaches or grows anything. It reads where each disk was mounted from the VM's Proxmox notes: after each switch whose `findmnt` check passes, the deploy records a `nixlab-data-disks: scsi1=/var/lib/postgresql scsi2=/srv/backups` line there, next to the address it records. A VM deployed before the record has only the one disk a type mounted at its own path, so that is assumed. A new VM skips the check. (Built this way rather than with `findmnt` over SSH, because the deploy only finds the VM after `proxmox_vm` has run.)

- **No mount has changed, or a disk is new:** the deploy goes on as usual. A new disk is attached by `proxmox_vm` and mounted by the switch.
- **A mount has changed:** remounting while a service has files open is unreliable, so the deploy stops before Proxmox is touched unless it is run with `-e nixos_base_data_disk_move=true`. The message lists each changed disk with its slot, its old path and its new path, and names the flag. This follows `proxmox_vm_restart`.
- **A reordered list looks the same as changed mounts.** The message therefore adds: "if you reordered `data_disks`, put the entries back in their old order; the flag moves the mounts, not the disks." The check can't tell the two cases apart. Only you know which you meant, so the flag is the confirmation.
- **The VM can't be reached:** it doesn't matter here. The check needs only Proxmox, so it never grows a disk without it.
- **The flag is given:** the deploy runs `switch-to-configuration boot` and reboots, then checks the mounts.

After each switch, a check confirms that `findmnt` shows each disk at its `mount`, and the bind at `service_path` when there is one. If it doesn't, the deploy fails.

### 3.7 Checks

**Errors on the list:**

- The host has both `data_disk` and `data_disks`.
- `data_disks` isn't a list of 1 to 8 mappings of `{size_gb, storage, mount?, remove?}`.
- A disk after the first has no `mount`, and isn't marked `remove: true`.
- `remove` isn't `true` or absent.
- The service's disk is marked `remove: true`. That is the first disk on a type in the table in section 1: postgres, garage, gitea_runner and the rest, whose disk is mounted at the type's path under `/var/lib` (or bind-mounted there). The message says this disk can grow but can't be removed, and that destroying the host is the only way to delete it (decision 10).
- Two disks that aren't marked `remove: true` have the same mount, or one's mount is under another's (decision 6). This includes the first disk's `service_path`.

**Errors on each `mount`:**

- It isn't a string.
- It isn't an absolute, normal path: no trailing `/`, `//`, `.` or `..`.
- It contains a character outside `[A-Za-z0-9._/-]`. This keeps systemd unit names and Nix strings simple.
- It is `/`, or it is in or under `/nix`, `/boot`, `/etc`, `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`, `/proc`, `/sys`, `/dev`, `/run` or `/tmp`.
- It is exactly `/var`, `/var/lib`, `/root`, `/home` or `/home/<operator user>`. A fresh disk mounted there hides the files already there (decision 5).
- On the service's disk, it is under the type's path, or the type's path is under it, so the bind mount would be inside itself. Equal paths are fine.

**Warning:** a first disk on a type that doesn't use one, without `mount`: "mounted at /data; nothing on a <type> uses it unless you put it there." It means a disk added through the UI isn't a surprise.

### 3.8 The other readers

- **`network_move.py`** copies `data_disks` as it copies `data_disk`.
- **`install/home_core.py`** sets the storage on every disk.
- **`ui_host.py`** is the UI machine's own single disk, and stays as it is.

### 3.9 Web UI

- **`/api/schema`** adds `data_disk_mounts` (type → default path), `data_disk_default_mount` (`/data`) and `data_disks_max` (8).
- **Host form:** a repeatable data disk row with `size_gb`, `storage` and `mount`, plus an "Add disk" button. The first row's mount placeholder is the type's default, and its help explains the bind mount for types that use the disk. The form writes `data_disk:` while there's one disk and `data_disks:` once there are more, so files with one disk keep their short form.
- **Removing a disk:** each row other than the service's disk has a "Remove" button. It sets `remove: true`. The row is then shown struck through, with "Removed when Remove disks runs" (3.10). The service's disk has no button, and its help says it can grow but can't be removed. A placeholder row can be deleted outright only when it is the last row and its slot is empty in Proxmox.
- **Remove disks action:** the VM panel offers "Remove disks" when an entry is marked and its disk is still attached. It runs `remove-data-disk` like the destroy action runs `destroy-host`. It lists the disks it will delete (slot, size, mount) and asks you to type the host name.
- **Palette:** an optional "Data disk, GB" field for every type. Types that need a disk keep the required field. More disks are added in the host form.
- **Hardware data:** `data_disk_gb` becomes `data_disks`, a list of `{size_gb, mount}`. Cards show `data 100 GB` for one disk at its default path, and `data 100 + 500 GB` for several. The VM panel lists each disk with its mount.
- **`network_diagram.py`:** the column lists each disk as "N GB on storage at /path". Placeholders are left out.

### 3.10 Removing a data disk

**What can be removed:** a disk in `scsi1` to `scsi8` whose entry is marked `remove: true` and whose serial is the one that entry expects.

**What can never be removed** (decisions 8 and 10):

- **`scsi0`, the OS disk.** On a linked clone it is backed by the template's base image, which other VMs share.
- **Anything else outside the data slots,** such as the cloud-init drive.
- **A volume that is a template's base image,** whatever slot it is in. On a linked clone, that is a volume named `base-<id>-disk-<n>`, or one backed by such a volume.
- **The service's disk** on postgres, garage and the other types in section 1. It can grow, as today, but it can't be removed. The network file check refuses `remove: true` on it (3.7), and the playbook checks again. Destroying the host is the only way to delete it.
- **Any disk on a VM that is a template** (`template: 1`), **or that isn't tagged as the project's** for this network (`nixlab`, `net-<network>`), the same rule `destroy-host` uses.

These rules are a filter, `proxmox_data_disk_removable`, which gets the VM's Proxmox config and the entries to remove. The playbook refuses if it returns any problem, before it changes anything.

**The playbook:**

```
ansible-playbook playbooks/remove-data-disk.yaml -e network=lab -e host=dev2
```

It removes every disk on the host that is marked `remove: true` and still attached. It only runs if the network file passes its checks.

1. **Lists** each disk to be removed, with its slot, serial, size, storage and mount, and asks you to type the host name. `-e confirm_remove=<host>` skips the prompt for scripts, as `destroy-host` does.
2. **Checks** with `proxmox_data_disk_removable`.
3. **Builds the host's configuration without those mounts** and sets it for the next boot (`switch-to-configuration boot`). Nothing is unmounted under a running service.
4. **Shuts the VM down** cleanly, with no forced stop, as `proxmox_vm` does. If it doesn't stop in time, nothing is detached and the playbook fails.
5. **Detaches** each disk. **Deletes** its volume, unless `-e keep_volume=true` is given: then the volume stays in Proxmox as an unused disk, to be re-attached or deleted by hand.
6. **Starts the VM** and waits for it. Checks with `findmnt` that the removed mounts are gone and every other disk is mounted where it should be. Updates the network's diagram docs.

If it stops after step 3, the disk is still attached and simply no longer mounted. Running the playbook again finishes the job.

**After removal,** the entry stays in the network file as a placeholder (section 2). Deploys pass it by. If the removed disk was the last entry, its placeholder can be deleted from the file.

## 4. Docs

- [networks/README.md](../../../networks/README.md):
  - the `data_disk` and `data_disks` rows: every type, `mount` and its defaults, 8 at most, append only;
  - a short "Data disks" section with the examples from section 2, the move flag, and removing a disk: `remove: true`, the playbook, `keep_volume`, placeholders, and which disks can't be removed.
- `playbooks/remove-data-disk.yaml`: a header comment like `destroy-host.yaml`'s. The root `README.md` lists it with the other playbooks.
- [roles/README.md](../../../roles/README.md#data-disk): the Data disk section. A new type adds itself to `DATA_DISK_MOUNTS` instead of mounting the disk itself, and `vm.data_disk` is the service's disk.
- [roles/proxmox_vm](../../../roles/proxmox_vm/) defaults and README: `proxmox_vm_data_disks` and the slot checks.
- Each role README in the table: the first disk's default path, that `mount` can change it, that it can grow but can't be removed, and that more disks are possible. The workstation README: disks at `/data` and elsewhere, owned by its user.
- The `host-types` and `nixos-module` skills, and `docs/ARCHITECTURE.md`.

Each story updates the docs for what it changes. D4.1 covers whatever is left.

## 5. Decisions

All taken on 2026-12-29.

1. **A type that uses a disk keeps its path by a bind mount, rather than moving the service's data directory.** Taken. Moving the data directory would mean per-service options: `services.postgresql.dataDir`, k3s `--data-dir`, Docker `data-root`, and jupyter's `DynamicUser` state in `/var/lib/private`, which can't move at all. Each would need its own test, and changing it on a running host would mean moving data. A bind mount needs no service changes, and moving `mount` moves no data.
2. **A disk's identity is its position in the list,** with serials `<type>-data`, then `<type>-data2` to `<type>-data8`. The alternative is a `name:` per disk in the serial. Taken. Position keeps the first serial unchanged and fits Proxmox's 20-byte limit. A name would be safer against reordering, but `<type>-data-<name>` overflows 20 bytes for longer type names. Instead:
   - the slot check (3.3) catches a slot the template uses, and an entry deleted from the file while its disk is still attached;
   - the mount check (3.6), which runs in `proxmox_vm` before any disk changes, catches reordering before any disk is grown or attached.
3. **`/data` is the default for the first disk of other types,** and every later disk must name its `mount`. Taken. A single disk added without a path still ends up somewhere predictable, and the warning in 3.7 points it out.
4. **The workstation's user owns a workstation's mounts.** Root owns them on every other type. Taken. A workstation is the only type where a person works in the files directly. An `owner:` key could come later if another type needs one.
5. **Refuse `/home` and the operator user's home** rather than copying the existing files onto the new disk. Taken for now. A disk mounted there hides the user's tools and dotfiles. Copying them over on the first mount would be a story of its own, and `/data` meets the need.
6. **No mounts inside other mounts,** even `/data` and `/data/fast` on separate disks. Taken. Nested mounts need ordering between their units, and a missing outer disk would leave the inner one mounted on the root disk. It can be allowed later with `requires-mounts-for` between disks.
7. **Changing a mount needs a flag and a reboot, not a live remount.** Taken. It follows `proxmox_vm_restart`, and it never unmounts a disk under a running service.
8. **The OS disk is never removed,** nor is anything outside the data slots. Taken. Only `scsi1` to `scsi8` with the expected serial can be removed. `scsi0`, the cloud-init drive, a template's base image, a template VM and an untagged VM are always refused (3.10).
9. **At most 8 disks per host.** Taken. Proxmox's `scsi` slots go much higher, but 8 keeps the serials short and the slot check bounded.
10. **A service's disk can grow but can't be removed.** Taken. This is the first disk on postgres, garage and the other types in section 1, mounted under `/var/lib`. The service can't run without it, so `destroy-host` is the only way to delete it.
11. **Removal is its own playbook, never part of a deploy.** Taken. Removing a disk deletes its data, so it gets the same typed confirmation as `destroy-host`. A deploy refuses while a marked disk is still attached, so the network file and the VM can't drift apart unnoticed.
12. **`remove: true` keeps the entry's place,** rather than the entry being deleted. Taken. Disk identity is position (decision 2), so deleting an entry from the middle would shift every disk after it.
13. **The volume is deleted by default, and `-e keep_volume=true` only detaches it.** Taken. Deleting is what was asked for. Keeping the volume is the way to recover from a mistake, and the typed host name guards the default.
14. **The VM is shut down for the detach** rather than having the disk hot-unplugged. Taken. The new configuration no longer mounts the disk at boot, so nothing has it open when it goes. A shutdown that times out leaves everything attached.

## 6. Tests

Unit tests in a new `tests/test_data_disk.py`:

- the short and list forms, slots and serials, and resolving `mount` and its defaults in `vm.data_disks` and `vm.data_disk`, for a default type, a type with an optional disk, and a type without a disk;
- every check in 3.7;
- the slot checks in `proxmox_data_disk_slots`: deleted from the file while attached, marked `remove` while attached, a placeholder with an empty slot, the slot taken by the template, a new disk appended, a disk grown, and a reordered list (which they pass, because the mount check catches it);
- rendering `data-disk.nix.j2` for: the default path, a custom path (with the bind and `requires-mounts-for`), a type that doesn't use the disk, and several disks;
- the move check's comparison, as a filter: one changed disk among several, two disks swapped, a new disk, and a VM without disks;
- `proxmox_data_disk_removable`, against Proxmox config fixtures: a later disk on a full clone and on a linked clone (allowed); `scsi0`; the cloud-init drive; a `base-<id>-disk-<n>` volume; a serial that doesn't match its slot; the service's disk; a template VM; an untagged VM;
- the playbook's confirmation and the order of its steps, and that `keep_volume` skips the delete;
- the `/api/schema` fields and the `data_disks` hardware data.

The existing tests that use `data_disk:` stay as they are, and serve as the check that the short form still works. `scripts/check-eval.sh` evaluates every type with the default mount. `eval.yaml` gets a custom first-disk mount on a postgres host, plus a second disk on it, and two disks on a workstation. The web UI is built and tested in Docker.

## 7. Stories

| ID | Story | Done when |
|---|---|---|
| D1.1 | **Model and checks.** `data_disk.mount` and `data_disks:`. `DATA_DISK_MOUNTS` and `GENERIC_DATA_DISK_MOUNT`. `vm.data_disks` with slot, serial, mount and `service_path`. `vm.data_disk` is the first disk. Every check and the warning in 3.7. `network_move.py` and `home_core.py` handle the list. | Tests pass for both forms, defaults, all three kinds of type, and each error and warning. The existing suite passes unchanged. |
| D1.2 | **Proxmox slots.** `proxmox_vm_data_disks`, with the single form still accepted. `data-disk.yml` loops over slots. The `proxmox_data_disk_slots` filter and its refusals. `host_deploy` passes the list. | Filter tests pass. The UI host playbook's single disk still renders the same task vars. |
| D1.3 | **nixos_base owns the mounts, at the default paths only.** `modules/data-disk.nix.j2`, written to `/etc/nixos/data-disk.nix` and imported by `common.nix`. Every disk is formatted. The 13 roles drop their `fileSystems` blocks and `nixos_base_data_disk_serial`. The post-switch `findmnt` check. | `check-eval` passes. For one host of each of the 13 types, `config.fileSystems` evaluates the same before and after. Rendering is tested. |
| D1.4 | **A custom mount for the service's disk.** The disk mount and the bind mount with `requires-mounts-for`. The check confirms both mounts. | Rendering is tested. `check-eval` passes with a custom mount on a postgres host in `eval.yaml`. |
| D1.5 | **Disks no service uses.** Every disk on any other type, and the later disks of every type, mounted at their `mount` (or `/data` for a first disk). A workstation's mounts are owned by its user. | Rendering is tested for one and several disks. `check-eval` passes with a second postgres disk and two workstation disks in `eval.yaml`. |
| D2.1 | **Changing a mount on a deployed VM.** Record each disk's mount in the VM's notes after the check. Compare the record with the file in `proxmox_vm`, before any disk changes. Refuse without `-e nixos_base_data_disk_move=true`, with the reorder hint. With the flag, `boot` and reboot, then the check. | The filters are tested, including swapped disks and a host from before the record. The message is tested. The check comes before any disk change. |
| D2.2 | **Marking a disk for removal.** `remove: true` in the model and checks, including the refusal on the service's disk. Removed entries are skipped by `proxmox_vm` and `nixos_base`. The deploy refuses while a marked disk is still attached. | Model, check and slot-filter tests pass. Rendering skips marked entries. |
| D2.3 | **The removal playbook.** `playbooks/remove-data-disk.yaml` and the `proxmox_data_disk_removable` filter: confirmation, checks, boot configuration, shutdown, detach, delete or `keep_volume`, start, and the `findmnt` check. Its header comment and the docs. | Filter tests pass for every refusal in 3.10. The playbook's steps are tested. `ansible-playbook --syntax-check` passes. |
| D3.1 | **Web UI.** The `/api/schema` fields, the repeatable disk rows in the host form (short form for one disk, a Remove button on every disk but the service's, struck-through marked rows), the Remove disks action in the VM panel, an optional disk in the palette for every type, `data_disks` in the hardware data, the disks on cards and in the VM panel, and the diagram docs column. | The UI builds and its tests pass in Docker. The server and diagram tests pass. |
| D4.1 | **Docs** in section 4 not covered by earlier stories. | Every file in section 4 describes the new behaviour. |
| D5.1 | **Live check** on a throwaway `test` network. Needs your OK first. (1) A postgres host with the default mount: a redeploy changes only `/etc/nixos`. (2) A workstation with two disks, at `/data` and `/data-archive`, both owned by its user. (3) A second postgres disk appended at `/srv/backups`. (4) The postgres first mount changed to `/srv/pg`: refused without the flag; with it, after the reboot, the data is still there and PostgreSQL is running. (5) The two postgres entries swapped, with the second disk made larger than the first: the mount check stops the deploy, and both disks keep their sizes in Proxmox. Then put back. (6) The workstation's second entry deleted from the file: the slot check stops the deploy. Put back. (7) `remove: true` on the postgres service disk: refused by the checks. (8) `remove: true` on the workstation's second disk: the deploy refuses. `remove-data-disk` with `keep_volume=true` leaves an unused disk in Proxmox. Then the same on the second postgres disk without the flag: the volume is gone, `/srv/backups` is unmounted, and PostgreSQL is still running from its own disk. (9) The `scsi0` refusal is shown with a test VM's config, not by trying it. Then the network is destroyed, before committing. | Each step behaves as described, and cleanup is done. |
