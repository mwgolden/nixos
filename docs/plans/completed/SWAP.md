# Plan: swap on a host, set in its network file

No VM has swap today. The template's installer ([install-nix.yaml](../../../proxmox/scripts/install-nix.yaml)) makes a BIOS boot partition and one ext4 root partition across the whole 20 GB OS disk (`disk_size_gb` in [proxmox/defaults.yaml](../../../proxmox/defaults.yaml)). Nothing in `modules/`, `nixos_base` or any role sets `swapDevices` or `zramSwap`. When a host runs out of memory, the kernel's OOM killer stops a process. The only remedy is more `memory_mb`, which needs a restart and comes out of the node's memory whether it's used or not.

This plan adds one optional host key, `swap:`, that gives a host a swap file on its root disk, or compressed swap in memory (zram). It is off unless set, so no existing host changes.

**Done (2026-12-31).** Every story is built, and the live check (SW4.1) passed on a throwaway network. The decisions in section 5 were taken as recommended on 2026-12-30.

## Progress

- SW1.1 (2026-12-30): `swap:` in `HOST_KEYS`, `check_swap` (keys, `kind`, ranges, the k3s and transit gateway refusals, the zram warning), `resolve_swap` and `vm.swap`. `network_move.py` keeps it. The diagram's hardware data has `swap`, and the Hosts table of a network's docs gets a Swap column when any of its hosts has swap, so other networks' docs don't change. Tests in `tests/test_swap.py`. One change from 3.1: no half-disk limit in the validator, which doesn't know a template's `disk_size_gb` (it's in `site/proxmox.yaml` or the template's build settings); the deploy's free-space check (3.3) covers it.
- SW1.2 (2026-12-30): `modules/swap.nix.j2`, written by `nixos_base` to `/etc/nixos/swap.nix` and imported by `common.nix`; `{ }` from the UI host, the template installer, `check-template` and `check-eval`. zram sets `memoryPercent = 100`, so `size_mb` alone decides its size (the default, 50, would cap it at half the memory). `eval.yaml`'s postgres host has a file with swappiness and its workstation zram; both evaluate on 26.05 and 26.11, and the webserver stub, without swap, evaluates to the same derivation as on `main` on both. **What NixOS does with a resized file** (nixpkgs `nixos/modules/config/swap.nix`, 26.05): `mkswap-swapfile` truncates the file and writes it again with `dd` and `mkswap` when its size differs, with no `swapoff`; it has `restartIfChanged = false`, so a switch doesn't run it, and it only runs again when `swapfile.swap` starts (at boot). So 3.3 step 2 is needed: the deploy turns the old file off before the switch and starts the unit itself after it (SW1.3). zram (`zram.nix`) uses zram-generator and sets no sysctl.
- SW1.3 (2026-12-30): `plugins/filter/swap.py` (`swap_state`, `swap_before`, `swap_after`, `swap_problems`), `roles/nixos_base/files/swap-state.sh`, and `swap-before.yml` and `swap-after.yml`, which `switch.yml` includes around every kind of switch (in place, with a move, the system a template move built, and the boot-and-restart of a moved data disk mount). Two differences from 3.3: the checks run after the build rather than before it, so the free space counts what the build added to the store, and just before the switch, after a cluster node's restart wait. Swap that isn't `/swapfile` or `/dev/zram0` (made by hand) is left alone. Removing `swappiness` leaves the running value until the next restart, as the switch only applies sysctls that are set. Tests in `tests/test_swap.py`; `--syntax-check` passes on `deploy-host`, `deploy-network` and `move-template`, and the filters were run through Ansible's templating.
- SW2.1 (2026-12-30): `/api/schema` has `swap_refused_types`. The host form has a **swap** group after the data disks, with `size_mb` (empty: no swap, which takes `swap:` out), then `kind` and `swappiness` once there is a size; it isn't offered on k3s nodes or the transit gateway (`swapChanges` in `forms.tsx`). The card's hardware line ends with `swap 2 GB` or `zram 1 GB`, and the VM panel shows the same form. `swap_kinds` and `swap_size_mb_range` in 3.5 weren't needed: the form names the kinds, and the range is in the field's hint and the validator's message. Checked with `npm run typecheck`, Vitest and `npm run build` in Docker, and in a headless harness at 1000 and 400 px (a zram host with a problem, a host without swap, a k3s agent without the group).
- SW3.1 (2026-12-30): `networks/README.md` has the `swap` row, a Swap section, and the checks and warning; the root `README.md` the deploy step; `ui/README.md` the form group and card; `roles/README.md` the `nixos_base` row and a Swap section for new types; the k3s READMEs a No swap section; `docs/ARCHITECTURE.md` the tree; the `nixos-module` skill a Swap rule and the `/etc/nixos` row, and the `host-types` skill the `swap` row.
- SW4.1 (2026-12-31): live check on a throwaway `test` network (router 901, workstation `test-ws` 902 with 2048 MB of memory, on the 26.05 template), deployed first from `main` so `test-ws` started as an existing host. Every step passed:
  1. Redeploying `test-ws` from this branch without `swap:` kept the same system path; `/etc/nixos/swap.nix` was `{ }`.
  2. `{size_mb: 1024}`: `/swapfile` on, 1 GiB, `-rw------- root`. The switch made it and turned it on.
  3. With some pages in it, grown to 2048: the deploy turned it off before the switch, and the switch made it again at 2 GiB and turned it on. `swap-after.yml` had nothing left to do.
  4. `size_mb: 20000` with 13405 MB free: stopped before the switch with "a 20000 MB swap file needs 17952 MB more on the root disk…". The system path and the 2 GiB file stayed as they were.
  5. `kind: zram, size_mb: 1024`: the file was turned off and deleted, and `/dev/zram0` was on at 1 GiB, started by the switch.
  6. `swappiness: 10`: `/proc/sys/vm/swappiness` was 10.
  7. Not in the list above: zram grown to 1536 while on. The switch doesn't resize it, so `swap-after.yml` stopped `dev-zram0.swap`, restarted `systemd-zram-setup@zram0` and started it again; it came back at 1.5 GiB.
  8. `swap:` removed: no swap, no `/swapfile`, no failed units, and the system path was the first one again. Swappiness stays 10 until a restart, as recorded under SW1.3.
  9. A k3s agent with `swap:` was refused by validation: "a k3s_agent host can't have swap: kubelet won't start with swap on (its failSwapOn is true). Remove swap:."

  Fixes from it: the two stop messages said "Nothing was changed", but `/etc/nixos` has the new `swap.nix` by then, as after any failed deploy; they now say the host wasn't switched and its swap is as it was, and `networks/README.md` says the same. Two comments pointed at a `tasks/swap.yml` that doesn't exist. The network, its bridge and the test files were removed afterwards.

## 1. What exists

| Area | Today | Gap |
|---|---|---|
| Template disk | `sda1` BIOS boot, `sda2` ext4 root to 100%. Every clone starts from it. | No swap partition, and adding one would mean repartitioning every clone. A file on the root disk needs no repartitioning. |
| Network file | `cpu`, `cores`, `memory_mb` per host (`HOST_KEYS`, [network_config.py:86](../../../plugins/filter/network_config.py#L86)), checked at [network_config.py:1363](../../../plugins/filter/network_config.py#L1363). | No swap key. |
| Per-host Nix | `nixos_base` writes `/etc/nixos/data-disk.nix` from `modules/data-disk.nix.j2`. `common.nix` imports it. The UI host, the template installer, `check-template` and `check-eval` write it too. | Nothing for swap. A `swap.nix` follows the same path. |
| k3s | `k3s_common` runs kubelet with its defaults. | Kubelet refuses to start with swap on (`failSwapOn` is true by default). |
| OpenBao | The NixOS unit already turns off swap for the service ([configuration.nix:33](../../../roles/openbao/files/configuration.nix#L33)). | None: swap on the host doesn't put OpenBao's memory on disk. |
| Capacity warning | `network_config_capacity_warnings` adds up `memory_mb` against the node. | Swap uses no node memory (a file) or comes out of `memory_mb` (zram), so the warning stays as it is. |
| Web UI | `cpu`, `cores`, `memory_mb` in the host form ([forms.tsx:714](../../../ui/web/src/forms.tsx#L714)), in the hardware data and on cards. | No swap field. |

## 2. The network file

```yaml
hosts:
  - name: spark1
    type: spark_worker
    memory_mb: 8192
    swap: {size_mb: 4096}                 # a 4 GB file, /swapfile, on the root disk

  - name: dev
    type: workstation
    swap: {kind: zram, size_mb: 2048}     # up to 2 GB of compressed swap in memory

  - name: db
    type: postgres
    swap: {size_mb: 2048, swappiness: 10} # swap only under pressure
```

| Key | Required | Meaning |
|---|---|---|
| `size_mb` | yes | 256 to 65536. For a file, its size on the root disk. For zram, the most memory the compressed device may take. |
| `kind` | no | `file` (default) or `zram`. |
| `swappiness` | no | 0 to 200, `vm.swappiness`. Not set: the kernel's default (60). |

Removing `swap:` turns swap off on the next deploy and deletes the file (3.4).

## 3. Design

### 3.1 The model and checks

- `swap` joins `HOST_KEYS`. `check_swap` checks the mapping: only the three keys, whole numbers in range, `kind` one of two.
- Refused on `k3s_server` and `k3s_agent`, with a message naming kubelet's `failSwapOn` (decision 3).
- Refused on `transit_gateway`, as data disks are.
- **A file must fit.** The validator can't see the disk, so the deploy checks before the switch (3.3).
- A warning when `kind: zram` and `size_mb` is more than `memory_mb` (or the template's): zram can't usefully take more than the VM has.
- `vm.swap` in the VM model: `{kind, size_mb, swappiness}` or absent.
- `network_move.py` copies it when a host moves. `network_diagram.py` lists it with the hardware, and in a Swap column of the Hosts table when any host of the network has swap.

### 3.2 `swap.nix`

`modules/swap.nix.j2`, written by `nixos_base` to `/etc/nixos/swap.nix` and imported by `common.nix`, like `data-disk.nix`:

```nix
# Generated by Ansible from modules/swap.nix.j2. Do not edit on the host.
{ ... }:
{
  # A file on the root disk: nothing to repartition on a linked clone.
  swapDevices = [ { device = "/swapfile"; size = 4096; } ];
  boot.kernel.sysctl."vm.swappiness" = 10;
}
```

For zram: `zramSwap = { enable = true; memoryMax = <size_mb * 1048576>; };`. Without `swap:` the file is `{ }`.

- `/swapfile`, not under `/var/lib`, so it is never on a data disk or inside a bind mount (decision 2).
- NixOS creates the file at the given size with its `mkswap-swapfile` unit, mode 0600, before `swapfile.swap` turns it on.
- The UI host, the template installer, `check-template` and `check-eval` write `{ }`, so `common.nix`'s import always resolves. The template itself never has swap.

### 3.3 The deploy

In `nixos_base`, after the build and just before the switch (`swap-before.yml`):

1. **Free space.** For a new or larger file, `df` on `/` must show `size_mb` (less the current file's size) plus 2 GB to spare for the Nix store. Otherwise stop, naming the free space and suggesting a smaller file, zram, or a larger OS disk.
2. **Resizing.** Whether NixOS' `mkswap` unit recreates a file that is in use is checked in SW1.2. If it can't, the deploy runs `swapoff /swapfile` first, and only when the memory in use fits without it (`MemAvailable` above the swap in use). Otherwise it stops and asks for the change at a quiet time.

After the switch (`swap-after.yml`), the deploy makes or resizes the file (`systemctl start mkswap-swapfile.service`, then `swapfile.swap`) or resets zram (`systemd-zram-setup@zram0`), and then checks, in the style of `data-disk-check.yml`: `swapon --show` lists `/swapfile` or `/dev/zram0` at the expected size, and `sysctl vm.swappiness` matches when set.

### 3.4 Turning swap off

When `swap:` is removed, or `kind` changes:

1. If `/swapfile` is in use, the same memory check as 3.3 step 2. If the memory in use wouldn't fit, stop before anything changes.
2. The switch stops `swapfile.swap` (or the zram units), which runs `swapoff`.
3. After the switch, the deploy deletes `/swapfile` if it is still there.

A host deployed before this plan has no `/swapfile`, so step 3 does nothing there.

### 3.5 Web UI

- `/api/schema`: `swap_kinds`, `swap_size_mb_range`, `swap_types_refused` (the k3s types).
- Host form: a **Swap** group under memory, with size, kind and swappiness. Empty size: no swap. Not offered on refused types.
- `swap` in the hardware data. The card shows `swap 4 GB` (or `zram 2 GB`) after the memory, and the VM panel lists it.

## 4. Docs

- [networks/README.md](../../../networks/README.md): the `swap` row in the host keys table, and a short **Swap** section: file or zram, where the file goes, the free-space check, removing it, why k3s hosts can't have it, and that swap doesn't replace enough `memory_mb`.
- [roles/README.md](../../../roles/README.md) and the `nixos-module` skill: `swap.nix` next to `data-disk.nix`.
- `roles/k3s_server` and `roles/k3s_agent` READMEs: no swap, and why.
- The `host-types` skill: `swap:` in what a host can set.
- `docs/ARCHITECTURE.md` if it lists the files in `/etc/nixos`.

Each story updates the docs for what it changes. SW3.1 covers whatever is left.

## 5. Decisions

All taken as recommended on 2026-12-30.

1. **A swap file, not a swap partition or a swap disk.** Taken. A partition would mean repartitioning the root disk of every linked clone. A separate Proxmox disk would need its own slot next to the data disks' `scsi1` to `scsi8` and its own removal flow. A file needs neither, and NixOS manages it. A swap disk can be added later as a third `kind` if a host needs more swap than its root disk holds.
2. **The file is always `/swapfile` on the root disk.** Taken. No `path:` key: a file on a data disk would tie swap to that disk's mount order, and a data disk at `/data` can be removed (DATA-DISK.md 3.10).
3. **Refuse swap on k3s nodes.** Taken. Kubelet won't start with swap unless `failSwapOn` is off and swap behaviour is configured, which Kubernetes supports only partly. Allowing it later is a k3s story: `kubelet-arg` settings plus a test.
4. **Off by default, with no site-wide or template default.** Taken. Existing hosts must build the same system as before. A `swap` default in `site/templates.yaml` could come later.
5. **zram as a second kind.** Taken. It costs no disk space, suits hosts whose root disk is tight, and is a few lines of Nix. Leave it out if you want only files.
6. **The deploy turns swap off only when the memory in use fits.** Taken. Otherwise `swapoff` can push the VM into the OOM killer mid-deploy. It stops instead, and says why.

## 6. Tests

- `tests/test_swap.py`: the checks (every key, range, kind, refused types, the zram warning), `vm.swap` in the model, and `swap.nix.j2` rendered for no swap, a file, a file with swappiness, and zram.
- The free-space and memory checks as a filter (`swap_change_problem`), tested for: a new file that fits, one that doesn't, a larger file, a smaller one, removal with enough memory, and removal without.
- `network_move.py` keeps `swap`. The diagram docs show it.
- `scripts/check-eval.sh`: `eval.yaml` gets a postgres host with a file and a workstation with zram, evaluated on every template.
- The UI is built and tested in Docker (see `ui-web-build-in-docker`).

## 7. Stories

| ID | Story | Done when |
|---|---|---|
| SW1.1 | **Model and checks.** `swap` in `HOST_KEYS`, `check_swap`, the k3s and transit gateway refusals, the zram warning, `vm.swap`. `network_move.py` copies it. | Tests in `tests/test_swap.py` pass for every check. The examples still validate. |
| SW1.2 | **`swap.nix`.** `modules/swap.nix.j2`, written by `nixos_base`, imported by `common.nix`. `{ }` from the UI host, the template installer, `check-template` and `check-eval`. Find out from nixpkgs' `swap.nix` (on every release in use) what `mkswap-swapfile` does with a file that is in use and a different size, and write it down here. | Rendering is tested. `check-eval` passes on every template, and a host without `swap:` evaluates to the same system as before. |
| SW1.3 | **The deploy.** The free-space and memory checks before the build (`swap_change_problem`), `swapoff` before a resize if SW1.2 shows it's needed, deleting `/swapfile` after removal, and the check after the switch. | The filter is tested. `ansible-playbook --syntax-check` passes. |
| SW2.1 | **Web UI.** The schema fields, the Swap group in the host form, `swap` in the hardware data, the card and the VM panel, and the diagram docs. | The UI build and its tests pass in Docker. The form is checked in the headless harness. |
| SW3.1 | **Docs** in section 4 not covered by earlier stories. | Every file in section 4 describes swap. |
| SW4.1 | **Live check** on a throwaway `test` network. Needs your OK first. (1) A workstation with no `swap:`: a redeploy builds the same system path. (2) `swap: {size_mb: 1024}`: `/swapfile` is on, 1 GB, mode 0600. (3) Grown to 2048 while in use: the deploy resizes it. (4) A size that doesn't fit the disk: stopped before the build, with nothing changed. (5) Changed to `kind: zram`: the file is gone and `/dev/zram0` is on. (6) `swappiness: 10` is applied. (7) `swap:` removed: no swap and no `/swapfile`. (8) A k3s agent with `swap:` is refused by validation. Then the network is destroyed, before committing. | Each step behaves as described, and cleanup is done. |
