# NixOS templates: what's left after the rollout

[NIXOS-TEMPLATES.md](completed/NIXOS-TEMPLATES.md) is done. It added the templates, pins, moves, the Templates page and the daily pin check. On 2026-12-22 it moved every `home` host and the UI machine to `nixos-2611` (NixOS 26.11). This plan covers what that rollout left:

1. moving the agent-developer network's hosts (A);
2. removing the move snapshots, now and after that move (S);
3. then making `nixos-2611` the default and retiring `nixos-2605` (R).

Nothing here needs new code. Each story is a live change, and **each one starts only when the user agrees**.

## Status

Not started. Written 2026-12-23.

## Progress

| Story | Status | Notes |
|---|---|---|

(A row per story, newest first, as in the plan before.)

## Where things stand (2026-12-23)

| Machines | Template | Pinned | Move snapshots |
|---|---|---|---|
| `home`: gitea (102), ws (109), nats (118), openbao (120) | `nixos-2611`, `template:` in `home.yaml` | `1fbe61b` | two each: `nixlab-pre-nixos-2605-…` (F16.1–F16.2) and `nixlab-pre-nixos-2611-…` (F16.4) |
| UI machine (101) | `nixos-2611`, `ui-host/settings.yaml` | `1fbe61b` | two: `…-nixos-2605-202612221539` (F16.3) and `…-nixos-2611-202612221810` (F16.5) |
| agent-developer: VMs 301–310 | `nixos-2605`, as the site's default: no host or network names a template | not pinned or moved by F16 | none |
| `lab`, `workstation-lab` | in the network repository, not deployed | — | — |

Points that bear on the timing:

- **26.05's support is expected to end on 2026-12-31.** After that, agent-developer runs a release that gets no more fixes. The Templates page already flags it. So A should not wait long into January.
- The daily check has drafted a newer 26.05 pin: `cf9d2fb` (2026-09-18) to `d2459b1` (2026-12-21). It only matters if agent-developer stays on 26.05 for a while (A2).
- `local-lvm` (LVM-thin) is 4% used, so the snapshots aren't short of space yet. The Templates page marks them **old** after 14 days, from about 2027-01-05.

## Rules for this plan

- **Claude doesn't run anything against agent-developer** or VMs 301–310: no deploy, move, verify, destroy, snapshot or Proxmox change. Agents work on that network. The user starts its runs, from the UI or a terminal. Claude may help by reading files, preparing network file changes for the user to review, and reading results the user shares.
- One host per run, checked before the next, as in F16.
- A move takes a snapshot first and rolls back to the previous generation on failure (NIXOS-TEMPLATES.md, 4.3). Rolling back to the snapshot is never automatic.

## A. Move agent-developer to 26.11

| Story | Change | Done when |
|---|---|---|
| A1 | **Choose when and in what order, with the network's users.** The order is the one the UI suggests (4.4): hosts nothing depends on first, then what they depend on, the router (301) last, since the whole network is cut off while it reboots. `openbao` (306) seals when it restarts, so it goes at a quiet time. Agents should be told the network will be down at times | An order and a time window written here |
| A2 | **Optional: pin to `nixos-2605` first,** if the move has to wait. Review the drafted pin (**Review pin…** on the `nixos-2605` card), save, release, then **Update hosts on nixos-2605…** for agent-developer. It keeps the network patched until the move. This is a revision update, not a release move. Skip it if A3 follows soon | Every host there pinned, or skipped |
| A3 | **Check what changes for each type on 26.11.** F13 showed every type evaluates on 26.11, but a service can still change its settings or data at runtime. What's known: PostgreSQL stays on 17 (`postgres_version`), so its data needs no upgrade. Gitea 28's `[migrations]` keys were renamed (F16.4), but agent-developer has no `app-settings/agent-developer/`, so none apply. Still to read: the 26.11 release notes for garage, monitoring (Grafana, Prometheus), openbao, the gitea runner and the workstation type | A list of changes needed, or "none", here |
| A4 | **Move each host** in A1's order. For each: set `template: nixos-2611` on the host in `agent-developer.yaml` (in the UI's editor or a commit to the network repository), make and select a release, then **Move to nixos-2611…** on the host's panel, or `nixlab-ui playbook playbooks/move-template.yaml -e network=agent-developer -e host=<host>`. Check the host before the next one. Once all ten have moved, `template: nixos-2611` can go on the network instead, and the per-host lines can be removed | All ten on `nixos-2611`, no rollbacks left in place |
| A5 | **Afterwards:** the dev workstation, the runner and the collector do the work, so check them as the network's users see them: a clone and push to `gitea`, a runner job, the collector's writes to `postgres`, and Grafana | The users say it works |

## S. Remove the move snapshots

A move snapshot can be removed once its host has run for a while without problems. Each NixOS machine also keeps its previous generation to switch back to.

| Story | Change | Done when |
|---|---|---|
| S1 | **`home`'s 26.05 snapshots** (VMs 102, 109, 118, 120), from the Templates page: **Remove** on each, or **Remove snapshots older than…**. The user is doing these from the UI | Gone |
| S2 | **The UI machine's 26.05 snapshot** (`nixlab-pre-nixos-2605-202612221539` on VM 101). The page lists it, but VM 101 isn't in a network file, so it gives the command instead: `qm delsnapshot 101 nixlab-pre-nixos-2605-202612221539` on the Proxmox host. It covers both disks (20 GB root, 60 GB data) | Gone |
| S3 | **The 26.11 snapshots** of `home` and the UI machine, after a week or two on 26.11 without trouble (about 2027-01-05, when they're marked old). The same as S1 and S2 | Gone; no `nixlab-pre-*` on `home` or VM 101 |
| S4 | **agent-developer's snapshots** from A2 and A4, after the same wait, removed by the user | No `nixlab-pre-*` on VMs 301–310 |

## R. Retire 26.05

After A, no host uses `nixos-2605`.

| Story | Change | Done when |
|---|---|---|
| R1 | **Make `nixos-2611` the default** in Admin, **Site settings**. With nothing left on `nixos-2605`, **Pin current hosts** has nothing to pin. `lab` and `workstation-lab`, when first deployed, then clone `nixos-2611`. This checkout's `networks/site/templates.yaml` gets the same change | `default: nixos-2611` in both |
| R2 | **Retire the `nixos-2605` template**: remove it from `site/templates.yaml` once nothing names it (the validator refuses a file that still does), remove its ISOs (**Clean up**, or **Delete** on each), and destroy template VM 110 from Proxmox, after checking that no VM is a linked clone of it. LVM-thin doesn't record a clone's parent, so check the clones' disks too. Until then, the daily check keeps drafting new 26.05 pins: dismiss them | No `nixos-2605` in the site file, no VM 110, no 26.05 ISOs |

The next release, 27.05, starts the same way: **New template…** on the Templates page, then moves as in A. NIXOS-TEMPLATES.md, 3.10 and 3.11, describe it.
