# Plan: more than one NixOS template, chosen per host, and moving hosts between them

Today there is one template. It is VM 110 (`nixos-template`), and it is described by scalar variables in [proxmox/vars.yaml](../../../proxmox/vars.yaml): `template_vm_id`, `template_vm_name`, `template_cores`, `template_memory_mb`, `template_disk_*`. `flake.nix` has one `nixpkgs` input (`nixos-26.05`), which builds one installer ISO. Every new VM is cloned from 110, and every VM rebuilds against whatever NixOS channel its template installed.

We will want templates for different NixOS releases, and perhaps with different settings: 26.05 for the hosts we have now, and 26.11 for new hosts and for hosts moved onto it. This plan:

1. adds **named templates**, each with its own NixOS release, nixpkgs pin, Proxmox VM and build settings;
2. lets a **host** pick its template, with a **network** default and a project-wide default above that;
3. makes the release a host runs **something the deploy knows and pins**, rather than whatever channel its clone happened to get;
4. adds a **non-destructive process for moving an existing host to another template**, by upgrading the VM in place, with a Proxmox snapshot taken first and an automatic rollback if it fails;
5. adopts today's hosts onto a template that describes what they already run, **without changing any VM**;
6. moves **site settings and template definitions out of the code repository** into the network repository, so that every value about this site is editable, checked and released like a network file, and templates can be **created from the UI**. The code keeps only defaults, and each of them can be overridden;
7. shows when a template's pin is **behind its release branch or near end of life**, and turns updating it into a reviewed change.

## Progress

**Done (2026-12-23).** Every phase is done, and every `home` host and the UI machine run `nixos-2611`. What the rollout left is in [NIXOS-TEMPLATES-FOLLOW-UP.md](../NIXOS-TEMPLATES-FOLLOW-UP.md): moving the agent-developer network (not pinned or moved here), removing the move snapshots, and retiring `nixos-2605`. `lab` and `workstation-lab`, listed in F16.2, aren't deployed. The decisions in [section 8](#8-decisions) were taken as recommended on 2026-12-20. Decision 1 was confirmed by phase 0's test on a throwaway VM. A review on 2026-12-20 corrected the move's build, switch and rollback (4.3), the phase 0 comparison, the `stateVersion` default and the list of settings readers, and added the GitHub reachability check, network-wide updates and the pin draft store. Work is tracked by the features and stories in [section 11](#11-development-plan). Started 2026-12-20. **Phases 0, 1 and 2 are done** (F2.9, moving the real UI machine's state, on 2026-12-21). **Phase 3 (F6–F9) is done** (2026-12-21): `home.nats` and the UI machine are adopted with no new generation. Phase 4 (F10–F13) started 2026-12-21: F10 (VM 110 adopted 2026-12-21), F11 and F12 (VM 110 rebuilt 2026-12-21) are done. F13 is done: the evaluation check, on the Tests tab; every type evaluates on 26.11; per-release catalogues; `nixos-2611` built on the UI machine and checked at VM 9011, and throwaway hosts deployed from it (2026-12-21). **Phase 4 (F10–F13) is done** (2026-12-21). **Phase 5 (F14, the move) is done** (2026-12-22). **Phase 6 (F15, the UI) is done** (2026-12-22). Phase 7 (F16, the rollout) started 2026-12-22: every `home` host and the UI machine are pinned, and every `home` host and then the UI machine moved to `nixos-2611` (26.11). **Phase 8 (F17) is done** (2026-12-22). **Phase 0 is done (2026-12-20)**: decision 1 (`fetchTarball` pinning) holds, and nothing in phase 0 calls for a change of plan beyond the edits it made to 3.4 and 4.3.

| Story | State | Notes |
|---|---|---|
| F1.1 | Done | `playbooks/template-inventory.yaml` (`4e0a38d`). Run on `home`; `lab` and `workstation-lab` have no VMs deployed today. The UI machine (101) and `home.gitea` (102, in the UI machine's network repository but not this checkout's `networks/`) were read with the same commands over SSH. Results below |
| F1.2 | Done | The token has `VM.Snapshot` and `VM.Snapshot.Rollback`, granted at `/` and so on `/vms` |
| F1.3 | Done | On throwaway VM 900 (linked clone of 110, 192.168.1.240). Results below; 3.4 updated |
| F1.4 | Done | Throwaway copy of `networks/examples/test.yaml` (VMs 901–903). Both the isolated LAN and the DMZ reach GitHub and the cache, so F9.4 is optional |
| F1.5 | Done | On VM 900. Rollback restores tags but **not notes**; growing a disk with a snapshot works. 4.3 updated |
| F1.6 | Done | VM 900 converted to a template; notes and tags edited through the API. VM 900 destroyed |
| F1.7 | Done | VMs 900–903, their volumes and their host keys are gone; bridges vmbr2 and vmbr6 (already there) kept. Nothing ran against `agent-developer` or VMs 301–310 |
| F2.1 | Done | `data_disk: {size_gb, storage}` in `ui-host/settings.yaml` (commented; defaults 60 GB on the machine's `storage`), checked by `ui_host_errors`, resolved by the new filter `ui_host_data_disk` (serial `nixlab-data`) |
| F2.4 | Done | `ui_host_state_action(found)` in `ui_host.py`: `none`, `move` or `stop` (disk missing, disk has files, something else mounted), every row tested. Done before F2.2 and F2.3, so their mount can depend on it |
| F2.2, F2.3 | Done | `ui-host.yaml` passes `ui_host_data_disk` to `proxmox_vm`. `playbooks/tasks/ui-host-state.yml` finds the disk and what holds `/var/lib/nixlab`, lists the disk read-only, decides with `ui_host_state_action`, stops on `stop`, and formats only a disk with no file system. `configuration.nix.j2` mounts the disk (`nofail`) and gives `nixlab-ui` and `nixlab-ui-cert` `RequiresMountsFor`, only when the state is on it. Rendered and evaluated with Nix both ways |
| F2.5, F2.6, F2.7 | Done | `playbooks/tasks/ui-host-move-state.yml` and `tasks/ui-host-old-state.yml` (`684b454`, fix `23ae837`). Live test below |
| F2.8 | Done | A new clone goes through the same move on its first run, before anything is installed, and its old directory is removed at once (`976c09c`). `install-home-core.sh` uses `ui-host.yaml`, so it gets the same |
| F3.1 | Done | `proxmox/defaults.yaml` (every default in 3.1's mapping, equal to today's `vars.yaml`) and `proxmox/schema/site-proxmox.json`, `site-templates.json`, tested in `tests/test_site_settings.py` |
| F3.2 | Done | `plugins/filter/nixlab_settings.py`: `load()` and the filter `nixlab_settings(code_root, site_dir)` give `{values, sources, errors, legacy, files}`. Merges key by key (one level down for `template_build`), checks against the schema with messages naming the file, falls back to `proxmox/vars.yaml` while there's no `site/proxmox.yaml`, and gives the old names (`legacy`) until F5.6. Today's `vars.yaml` through the fallback gives exactly today's values (tested) |
| F8.2 | Done | `identity.yml` includes `template-check.yml` right after the MAC check, before the host keys or anything else is written: it reads `/etc/nixos/nixpkgs.json` and `nixos-version` and branches only on `template_deploy_action` (stop fails the host with the message; the others carry on). Until F9.2, `pin` is handled like `adopt`. Each branch tested in a play with a stand-in `nixos-version` (`tests/test_template_check.py`) |
| F8.4 | Done | `record_nixpkgs` writes the notes' `nixpkgs: template=… release=… rev=…` line (`rev=channel:<rev>` when the VM has no `nixpkgs.json`), keeping other lines; `switch.yml` includes `template-record.yml` after the address record, which reads the VM's tags and notes again and sets the line and the `tpl-` tag only when they differ. The validator reads the line back (`recorded_nixpkgs`, F6.4). Notes tests in `test_network_templates.py` |
| F8.5 | Done | Adoption: a VM with no `nixpkgs.json` on its template's release is tagged and noted, and its nixpkgs left alone (no file written; the build uses its channel). **Live:** redeploying the throwaway `test-web` said "Adopting the VM as nixos-2605", tagged it `tpl-nixos-2605`, noted `rev=channel:cf9d2fb…` (its `nixos-version --revision`), made no new generation; a second redeploy changed nothing in the notes or tags |
| F8.3 | Done | `tpl-` is a project tag kind (`TAG_PREFIXES`, `template_tag`). `proxmox_tags_merge` now replaces only the kinds the desired tags mention, so `proxmox_vm`'s pre-switch tags (`nixlab`, `net-`, `type-`) keep the `tpl-` tag, and a new `tpl-` tag replaces any other; anyone else's tags are kept, as before. `_vm_summary` reads the template from the tag. Tag tests in `test_ownership.py` |
| F8.7 | Done | **Throwaway (2026-12-21):** the copy of `networks/examples/test.yaml` (VMs 901–903) was deployed with the phase 2 code, then redeployed with each phase 3 story: adopted without a new generation, `state-version.nix` written, `tpl-nixos-2605` and `rev=channel:…` recorded; `test-web` destroyed and redeployed as a pinned new host. A final full redeploy with all of phase 3 left every system's store path and generation unchanged. VMs 901–904 destroyed, their host keys forgotten. **Real (2026-12-21, with the user's OK):** this checkout's `home.yaml` had drifted from the UI's selected release (no `gitea`, an explicit `secrets: files`), so the deploy ran on the UI machine, with its own files and secrets. First `ui-host.yaml` installed `87a075f` there: the UI machine was adopted (`state-version.nix` written, `tpl-nixos-2605`, `rev=channel:cf9d2fb…`), still generation 11 with the same system path, the UI up. Then `nixlab-ui playbook playbooks/deploy-host.yaml -e network=home -e host=nats` on the UI machine: "Adopting the VM as nixos-2605", `failed=0`, nats still generation 10 at the same store path (`dhlrhvw7…`), `nats` active, VM 118 tagged and noted. **F8 done; phase 3 done** |
| F17.4 | Done | **Pin drafts on the Templates page.** `GET /api/templates` gives each card `pin_draft` (`{from, to, compare_url, found, checked, ahead_by}` or null) from `PinDrafts.drafts()`, read against the branch's pins as **Update pin…** is, so a draft whose `from` no longer matches is dropped there; `pin_draft_error` when the folder can't be read. The card says "A newer pin is ready to review" with the new revision and date, the commits since the pin (linked to the comparison) and when the check found it. Admins get **Review pin…** and **Dismiss**; others see it with "Saving it needs the admin role". **Review** (`POST /api/templates/{name}/pin-draft`, admin) loads the draft's pin with `NewTemplates.draft_pin`, which refuses no draft (404) and one that isn't a whole pin on the template's branch (409), and opens the **Update pin…** dialog filled in from it, without asking Nix again, with **Pin the head now instead**. **Save pin** is the usual `PUT …/pin`, checked with every network file and committed, and removes the template's draft, whichever pin was saved. **Dismiss** is `DELETE …/pin-draft` (admin): the next daily check drafts it again while the pin is behind. `ui/README.md` says so. Tests: `PinDraftReview` in `tests/test_ui_freshness.py` (Review and its refusals, the card, review then save, saving another pin, dismiss, a draft whose pin moved, operators and viewers refused). Checked in the harness with the real draft's values: admin, operator, dark, 400px and the dialog. **Phase 8 (F17) done**. **Installed on the UI machine (2026-12-23)** with `ui-host.yaml` (`failed=0`, code `1e8b959`). The timer's first firing, at the switch, was skipped by its condition until the install step brought `pindrafts.py`, as designed; started by hand once, it drafted `nixos-2605` from `cf9d2fb` to `d2459b1` (6,162 commits) in 39 seconds, found `nixos-2611` current, and left the network repository as it was. Next run from the timer: 2026-12-24 00:34 UTC |
| F17.3 | Done | **The daily pin check** (`ui/server/pindrafts.py`, 3.10). For each template in the branch's `site/templates.yaml` it asks GitHub for the comparison afresh (`Freshness.compare(refresh=True)`) and, when the pin is behind, pins the branch's head (`template_pin.branch_head` and `pin`) and writes `<template>.json`: `{template, from, to, compare_url, found}`, plus `checked` and `ahead_by`. It never commits, releases, deploys or writes in the network repository. A newer check replaces the draft; when the head is the draft's already, the draft is kept (and `found` with it) without asking Nix again. A draft goes when the branch has nothing newer, its template is gone, or its `from` no longer matches the pin (by the check, and whenever the drafts are read, for F17.4). When GitHub or Nix fails, the draft is kept and the check exits 1. Drafts go to `$NIXLAB_PIN_DRAFTS`, else `ui-state/pin-drafts/`. **UI machine:** `nixlab-pin-check`, a oneshot as `nixlab` from a daily timer (`Persistent`, an hour's random delay, 15 minutes after boot), skipped until the code has it, requiring the data disk's mount, with `NIXLAB_PIN_DRAFTS=/var/lib/nixlab/pin-drafts` (a tmpfiles folder, 0700). The UI service gets the same variable, and the state move stops and starts the new units. **Workstation:** `scripts/pin-check` from cron. `ui/README.md` says so. Tests: `tests/test_pin_drafts.py` (section 10's: a draft written, replaced, kept, dropped, GitHub unreachable, failures writing nothing, and a real git repository left untouched); `tests/test_ui_host.py` renders and evaluates the units. The opt-in Nix evaluation (`NIXLAB_TEST_NIX=1`) had been failing since F7.4 for want of a `state-version.nix` stub, now added. **Tried on a workstation (read-only, 2026-12-22):** `nixos-2605` drafted from `cf9d2fb` (2026-09-18) to `d2459b1` (2026-12-21), 6,162 commits; `nixos-2611` current; a second run kept the draft in 2 seconds. **Installed on the UI machine (2026-12-23)** with F17.4: see that row |
| F17.2 | Done | **ISOs on each card** (`Isos.tsx`): the template's ISOs from `build/` and Proxmox's ISO storage, each with its state (current, stale, unknown; **on Proxmox**), size, build date, pin, which template was built from it and whether Clean up keeps it. `nixos_templates.iso_states` works them out with the clean-up's own rules (`iso_clean_plan`'s keep list, and `_iso_built_from` from the template VMs' notes). The UI reads the storage with the new read-only `Proxmox.isos()` (`GET /nodes/<node>/storage/<iso_storage>/content?content=iso`), and says so when it can't. **Build ISO** (operator; `iso-build`) is disabled while the ISO lock is held or space is short. Per ISO: **Upload** (operator, when it's in `build/` and not on Proxmox); **Delete** (operator; new run kind `iso-delete`, `proxmox/clean-isos.yaml -e iso_remove=<name>`, lock `iso`), where `iso_delete_plan` refuses the ISO a template VM was built from, a name that's nowhere, and anything not `nixos-installer-*.iso`, before removing from `build/` and Proxmox; **Build template from this ISO** (admin, a current ISO, a template not built yet) or **Rebuild template from this ISO…** (admin, **Allow destroy**, the typed name and a code; the rebuild dialog carries the ISO). **Below the cards:** free space in `build/` and, where the machine has one, `/nix`, against `iso_build_min_free_gb` and `nix_build_min_free_gb` (`Template.space`); **Clean up** (operator; new run kind `iso-clean`, `./bootstrap.sh --clean`, lock `iso`); and the ISOs no declared template has. `GET /api/templates` adds `isos` with states, `iso_error`, `space`, `iso_busy`, and each card's `isos`. Tests: `IsoStates` and `IsoDeletePlan` in `tests/test_template_states.py` (including the playbook refusing before it removes), and `test_isos_on_each_card`, `test_isos_when_proxmox_storage_cant_be_read`, `test_free_space`, `test_clean_up`, `test_delete_one` and the roles in `tests/test_ui_template.py`. Checked in the harness with a fixture of every state, as admin, operator and viewer, in light and dark, and at 400px. No live run: the runs are `bootstrap.sh`'s stages, run live in F11, and a delete is the clean-up's removal for one name |
| F17.1 | Done | New run kinds in `ui/server/runs.py`: `iso-build` (`./bootstrap.sh [--template <name>] --iso-only`, lock `iso`) and `iso-upload` (`--upload-only build/<iso>`, lock `iso-upload`, shared). `template-build` takes an `iso` (`RunRequest.iso`, recorded on the run): `--from-iso build/<iso>`, refused (409) before the run starts unless the ISO's record holds the template's pin, by `iso_tool.py`'s own `from_iso_problem`, loaded from the server's checkout; an ISO without a record isn't offered `--allow-unknown`, which stays a terminal's. An ISO is named by `ISO_RE` (`nixos-installer-*.iso`, no path) and must be in `build/`. Neither ISO kind is in `ADMIN_ACTIONS` or needs a fresh code, so operators may run them (decision 16); a build from an ISO is `template-build`, admin only. The front end knows the two kinds' labels and the `iso` field (Run again keeps it); their buttons are F17.2. `ui/README.md`'s roles table and Templates text say so. Tests: `IsoRuns` in `tests/test_ui_template.py` (the arguments, bad and missing ISO names, a pin mismatch and a missing record, with a rebuild, other runs refusing an `iso`, the roles, and through the API as an operator and a viewer) |
| F16.5 | The UI machine on 26.11; snapshot kept for now | **Live (2026-12-22, with the user's OK: "move the UI machine to 26.11 with ui-host.yaml"):** this checkout's `networks/site/templates.yaml` now declares `nixos-2611` as the UI machine's network repository does (VM 9011, `1fbe61b`), and `ui-host/settings.yaml` sets `template: nixos-2611`. `ui-host.yaml -e ui_host_check_only=true` passed, then `ui-host.yaml -e template_move=true` from this workstation, after checking that no run was going on the UI machine. Preflight passed; built `7g6h211m…-nixos-system-nixlab-26.11.20261220.1fbe61b`; snapshot `nixlab-pre-nixos-2611-202612221810` with `nixlab-ui` stopped; switched, rebooted and checked: "now runs nixos-2611 (26.11, 1fbe61b), and passed its checks", generation 13 kept. The run's last step, installing the code, then refused because those two files weren't committed yet; they were, and a plain `ui-host.yaml` run installed it. Afterwards `nixlab-ui` is active, `https://192.168.1.2/api/session` answers 200, and `/var/lib/nixlab` is still on `/dev/sdb`. Every machine of the project now runs 26.11. **Still to do:** remove the ten move snapshots once the machines have run well |
| F16.4 | `home` on 26.11; snapshots kept for now | **Chosen with the user (2026-12-22):** all of `home` moves to `nixos-2611`, in the move order, gitea first: gitea, ws, nats, openbao. The UI machine isn't in this list and stays on `nixos-2605` for now. **Live (2026-12-22, with the user's OK: "move all of home to 26.11 in that order, gitea first"):** each move was its own change to the UI machine's network repository (committed as `matthew`), its own release, selected, then `nixlab-ui playbook playbooks/move-template.yaml -e network=home -e host=<h>`, each checked before the next. **`home.gitea`** (release `2026-12-22.1`, commit `72cb35e`): `template: nixos-2611`, and in `app-settings/home/gitea.yaml` `[migrations] ALLOW_LOCALNETWORKS: true` and `ALLOWED_DOMAINS: 192.168.1.31` became `EGRESS_MODE: strict` and `ALLOWED_HOST_LIST: 192.168.1.31:*`. Gitea 28 still reads the old keys, but logs a deprecation error for each, and its fallback would add `private:*,loopback:*` to the list (its `loadMigrationsFrom`); the new value keeps gitea 1.27's meaning, only that host on any port. `validate-network.yaml` passed first. Snapshot `nixlab-pre-nixos-2611-202612221659` with Gitea stopped; built `vwjmbmlw…-nixos-system-gitea-26.11.20261220.1fbe61b`; generation 13 kept. Afterwards `/api/healthz` 200, no deprecation messages since boot, `app.ini` has the new keys. **`home.ws`** (`2026-12-22.2`): snapshot `…202612221709` (crash-consistent); generation 14 kept. **`home.nats`** (`2026-12-22.3`): snapshot `…202612221716` with nats stopped; generation 11 kept. **`home.openbao`** (`2026-12-22.4`): its init file checked present on the UI machine (not read); snapshot `…202612221723` (crash-consistent); generation 9 kept; unsealed by the run after its reboot, then `initialized`, not sealed, active (OpenBao 2.7.4). Each `failed=0`, no rollback. All four run `26.11.20261220.1fbe61b` with no failed units. **Still to do:** remove the nine move snapshots (the five `nixlab-pre-nixos-2605-…` and these four) once the hosts have run well; choose when the UI machine moves to 26.11 |
| F16.3 | Pinned; snapshot kept for now | **Live (2026-12-22, with the user's OK):** from this workstation, `ansible-playbook playbooks/ui-host.yaml -e nixos_update=true`, after checking that no run was going on the UI machine. The preflight passed ("Pin it to nixos-2605 (26.05, cf9d2fb)"). It built `xqs6v2di…-nixos-system-nixlab-26.05.20260918.cf9d2fb`, took the snapshot `nixlab-pre-nixos-2605-202612221539` of both disks (20 GB root, 60 GB data) with `nixlab-ui` stopped, then switched, rebooted and checked, `failed=0`, and installed the code (`2b4cf44`). Afterwards the UI machine runs generation 13 (it was 12, on its channel) pinned to `cf9d2fb`. `nixlab-ui` is active and `/api/session` answers 200. `/var/lib/nixlab` is still mounted from the data disk (`/dev/sdb`). VM 101's notes say `rev=cf9d2fb…` with a `nixlab-moved:` line. Every machine of the project is now pinned |
| F16.2 | home done; lab and workstation-lab to do | **Live (2026-12-22, with the user's OK: "pin the rest of home one at a time"):** from the UI machine, `move-template.yaml -e network=home -e host=<h> -e nixos_update=true` for each, in the move order (dependents first, OpenBao last), each one checked before the next. **`home.gitea`** (VM 102, core, 60 GB data disk): snapshot `nixlab-pre-nixos-2605-202612221514` with Gitea stopped; generation 12 → 13; `/api/healthz` over HTTPS passes, no warnings since boot. **`home.ws`** (VM 109): snapshot `…202612221519` (crash-consistent: no services to stop); 13 → 14; no failed units. **`home.openbao`** (VM 120, 10 GB data disk): its init file checked present on the UI machine (not read); snapshot `…202612221525` (crash-consistent); 8 → 9; unsealed by the run after its reboot, then healthy, active and not sealed. Each `failed=0`, no rollback. All four `home` hosts (with `home.nats`, F16.1) now run `cf9d2fb` pinned, as VMs 102, 109, 118 and 120's notes say, each with its snapshot kept for now. `lab` and `workstation-lab` have no VMs deployed today (F1.1), so there's nothing to pin there yet |
| F16.1 | Pinned; snapshot kept for now | **Live (2026-12-22, with the user's OK):** from the UI machine (code `6de04cd`, release `2026-12-21.2`), `nixlab-ui playbook playbooks/move-template.yaml -e network=home -e host=nats -e nixos_update=true`. The preflight passed ("Pin it to nixos-2605 (26.05, cf9d2fb)"). It built `3z3dybm0…-nixos-system-nats-26.05.20260918.cf9d2fb` and took the snapshot `nixlab-pre-nixos-2605-202612221451` with `nats` stopped, then switched, rebooted and checked: `failed=0`. Afterwards `home.nats` runs `26.05.20260918.cf9d2fb` as generation 11 (it was 10, on its channel). `/etc/nixos/nixpkgs.json` pins `cf9d2fb`, the system and `nats` are healthy, `/etc/nixos.pre-move` is gone, and VM 118's notes say `rev=cf9d2fb…` (no longer `channel:`) with a `nixlab-moved:` line. Generation 10 is kept to switch back to. **Still to do:** remove the snapshot once nats has run well for a while (the Templates page's **Remove**, or `qm delsnapshot 118 nixlab-pre-nixos-2605-202612221451`). The run also noted, as every deploy of nats has, that VM 118's CPU type becomes `x86-64-v2-AES` (now `kvm64`) only on its next stop and start in Proxmox |
| F15.9 | Done | **Freshness**, as section 3.10's rules. `template_freshness` gives the pin's age and the commits since it (`ahead_by`, with how many days behind). Behind for more than 14 days needs attention (`FRESH_BEHIND_DAYS`, decision 11). So does an expected end of life within 60 days or past (`EOL_WARN_DAYS`, naming a newer template when one exists, else saying to declare one), and any host on the template whose notes say it isn't on the pin (one on its channel isn't, even at the same commit). `ui/server/freshness.py` reads GitHub's `GET /repos/NixOS/nixpkgs/compare/<rev>...<branch>` (public, unauthenticated, user agent `nixlab-ui`) and caches it for a day in `ui-state/freshness.json`. When GitHub can't be reached it keeps the last result with the error, and doesn't ask again for 15 minutes. The commit list stops at the newest 250, so a list cut short gives no start date and the pin's date stands in (**found live:** `cf9d2fb` is 6,131 commits behind, and the oldest commit listed made it look 10 days behind instead of 95). The cards show "Support: expected to end … · in N days", the pin's age, "N commits since the pin" linked to the comparison, when GitHub was read, and the reasons. `GET /api/templates-attention` (`Template.attention`) drives a badge on **Templates** in the navigation, read every ten minutes. **Update pin…** (admin; `POST /api/templates/{name}/pin`, then `PUT`) pins the head of the template's branch with `template_pin.pin` and shows the old and new revisions and dates and the compare link. Saving writes the `nixpkgs:` block with the comment-keeping editor, checks every network file, and commits "site: pin template &lt;name&gt; to &lt;rev&gt; (&lt;date&gt;)". Hosts are unchanged. The daily check and its drafts are F17.3 and F17.4. Tests: `FreshnessRules` in `test_move.py` (the rules for given dates and comparisons, the override, a kept error), `tests/test_ui_freshness.py` (the cache, a day's age, GitHub unreachable keeping the last result and waiting, never read, a list cut short, only a branch and a commit, the cards and badge, a host on its channel, Update pin and its API). **Live (read-only, 2026-12-22):** GitHub's comparison for the real pins. `nixos-2605`'s `cf9d2fb` (18 September) is 6,131 commits and 95 days behind, and 26.05's support is expected to end in 9 days. `nixos-2611`'s `1fbe61b` is the branch's head. Checked in the harness with those values: the cards, the badge, and the Update pin dialog. **Phase 6 done** |
| F15.8 | Done | **Site settings**, a tab of the Admin page (admin, even to read; `ui/server/site.py`, `SiteSettings.tsx`, `GET /api/site`, `POST /api/site/preview`, `PUT /api/site`). It shows the branch's `site/proxmox.yaml` as a form from `proxmox/schema/site-proxmox.json`, nested keys dotted (`template_build.address`), grouped (Proxmox, new VMs and templates, the template build, other). Each value is marked **site**, **default** or **changed**, the default shown in the empty field, and an emptied field goes back to the default (`prune_empty` drops an emptied `template_build`). The tab also picks the default template in `site/templates.yaml`. **Review changes…** shows the diffs and the checks of every network file with the new site texts (`Networks._check`). It warns when `api_host` or `node` changes, since deploys and the UI's own view of Proxmox follow once a release with the change is selected, and lists the hosts a new default moves (`template_changes`). **Pin current hosts** (moved here from F15.2, on by default) sets `network.template` to the old default on each network file that doesn't name its own and has hosts taking the default, so none move. Saving refuses if a site file changed since it was read (hashes), or while a run holds a pinned network, and commits everything in one commit ("site: change cores; make nixos-2611 the default template; keep home, lab on nixos-2605"). Tests: `tests/test_ui_site.py` (sources, setting and putting back with comments kept, nested values, the warnings, problems, nothing changed, a new default and the hosts it moves, Pin current hosts, a network with its own template left alone, an undeclared default, admin only, the save, the hash conflict, a refused save, the message). Checked in the harness against the real app: the tab, and a review with a new API host and a new default pinned (four diffs; the comments stay with the keys they describe) |
| F15.7 | Done | **Edit settings…** on each card (admin; `EditTemplateDialog`, `PUT /api/templates/{name}/settings`, `NewTemplates.edit_text`). It sets or clears the template's own build settings in the branch's `site/templates.yaml`; a cleared one inherits again, and each field shows what it inherits and from where. The comment-keeping editor writes it, every network file is checked with it (so a value the schema refuses isn't written), and it's committed as "site: change template &lt;name&gt;'s &lt;keys&gt;". `release`, `vm_id`, `vm_name` and the pin are refused, each with why (the pin comes with **Update pin…**, F15.9). **Rebuild to apply:** `template_build_settings` reads a template VM's own config (cores, memory, cpu, `scsi0`'s storage and size, the cloud-init drive's storage). `template_build_drift` compares it with the file, and the card lists each difference, "cores 2 → 4". **The release can't change:** `template_release_errors`, now part of `template_proxmox_errors`, refuses a template whose file release isn't what its VM's build record says, naming New template… as the way. Tests: `TemplateEdits` in `test_move.py` (VM 110's real config, drift, the release rule, in the validator's Proxmox checks), `Edit` and `test_edit_through_the_api` in `test_ui_newtemplate.py`, `test_build_settings_and_rebuild_to_apply` in `test_ui_template.py`. Read-only against the real Proxmox: neither VM 110 nor 9011 differs from its settings. Checked in the harness: a card with "Rebuild to apply", and the edit dialog |
| F15.6 | Done | **New template…** on the Templates page (admin; `ui/server/newtemplate.py`, `NewTemplate.tsx`). `GET /api/templates/new` gives the release branches GitHub has (`git ls-remote`, `nixos-YY.05`/`YY.11` only, cached an hour; if GitHub can't be read the branch is typed). Each is marked "checked by the code" when roles have settings catalogues for it (F13.4), or with the templates that already have it. It also gives a suggested name (`nixos-YYMM`), a VM ID (the next free one in 9000–9099, `VM_ID_RANGE`, free in Proxmox and not a host's or template's), and the build settings with the value each inherits and from where ("2, from default"). `POST` checks the form (name, unique; branch; ID in range and free; known build keys), writes `ui-state/template-drafts/<name>/request.json`, and starts the run kind `template-declare` (`scripts/template-declare.sh`, `template_declare.py`). That run pins the branch's head with `template_pin.pin`, writes a draft `site/` with the template in it, runs `scripts/check-eval.sh --template <name> --site <draft>` (the new `--site` option), and records `result.json`: the pin, whether every type evaluates, and which do and don't. `PUT /api/templates/new/<name>` checks the form again, sets the entry in the branch's `site/templates.yaml` with the comment-keeping editor, checks every network file with it (`Networks._check` with the site texts), writes it, commits "site: declare template &lt;name&gt; (NixOS &lt;release&gt;)" and pushes. `DELETE` discards a draft. Unfinished drafts can be carried on from the dialog. Tests: `tests/test_ui_newtemplate.py` (form, cache, GitHub down, ID suggestion, every refusal, the draft, saving with comments kept, a clash refused, the script with stubs, the run's arguments, admin only, the API). **Live (workstation, 2026-12-22, nothing in Proxmox):** a draft of `nixos-2511` from the scratch network files. The real run pinned `b6018f8` (2026-06-30) and evaluated every type with the Nix image in 80 s: 12 types evaluate, `gitea_runner` doesn't, recorded and listed. Saving into a writable scratch copy added the entry, kept the file's comments, and every network file passed. Draft and copy removed. Checked in the harness: the form with GitHub's real branches, and a carried-on draft with its result. **Found and fixed:** the Templates page failed on a VM listing without a `template` key, which only the harness's fake gives; it now reads it with `.get` |
| F15.5 | Done | **Update hosts on &lt;template&gt;…** on each card with hosts on it (admin). `move_update_plan` takes `only_template`, and `move-template.yaml -e host=all -e nixos_update=true` takes `-e update_template=<name>` (`move-all.yml` asserts it's declared). Only the hosts whose file asks for that template are updated, the rest are listed as left alone, and a release move asked of a host on another template no longer refuses the run. `GET /api/templates/{name}/update-plan` (`Template.update_plan`) gives, network by network, from the selected release's files and each VM's notes read fresh, the hosts to update in order, those on the pin already, those left out with why, and those whose release move would refuse the network's run. The dialog shows that first. Typing the template's name and giving a fresh code then starts one `template-update` run per network that has hosts to update and nothing refused (admin; `Template.update_guard` checks it again). Tests: `test_only_one_templates_hosts` in `test_move.py`, and `UpdatePlan` and `test_update_all_on_a_template` in `test_ui_template.py`. Checked in the harness with a plan from the fixture repository (lab: postgres, then router; home: webserver on the pin, two hosts not deployed). No live run: the network-wide update ran live in F14.11, and this adds a filter to it |
| F15.4 | Done | **Snapshots on the Templates page** (`Snapshots.tsx`, `GET /api/snapshots`): every move snapshot (`nixlab-pre-*`; never anyone else's) on the project's VMs, oldest first, with when it was taken, its age, and an **old** badge after 14 days (`SNAPSHOT_OLD_DAYS`, decision 8). The UI reads them with the new read-only `Proxmox.snapshots`. **New playbook** `playbooks/remove-snapshots.yaml -e network=<n>`, under the network lock, with either `-e host=<h> -e snapshot=<name>` or `-e older_than_days=<n>` (optionally one host), and `-e dry_run=true`. It touches only move snapshots, on VMs the file declares with that ID and that name. The filters `move_snapshot_hosts`, `move_snapshot_listings` and `move_snapshots` choose what goes. **New run kinds:** `snapshot-remove` (one, with a confirm), `snapshot-remove-old` (**Remove snapshots older than…**: the age, then the list, then one run per network) and `snapshot-rollback` (`move-template.yaml -e rollback_snapshot=`). The rollback needs **Allow destroy**, the typed host name and a fresh code, and `Template.rollback_guard` checks the VM and its snapshot against the run's files first. All three are admin only. A VM the selected release doesn't declare (such as the UI machine) gets the `qm delsnapshot` command instead. Tests: `RemoveSnapshots` in `test_move.py` (including two hosts that swapped VM IDs, which match neither), and `Snapshots` and `SnapshotArguments` in `test_ui_template.py`. **Live (throwaway, 2026-12-22):** VM 902, a linked clone of 110 named `test-web` as the scratch `test` network declares, with a move snapshot and one called `keep-me`. A dry run said what would go. `older_than_days=1` removed nothing, the snapshot being minutes old. A name it doesn't have, and `keep-me`, were refused, removing nothing. The move snapshot by name was removed and `keep-me` kept. `Proxmox.snapshots(902)` then read `['keep-me']`. VM 902 destroyed. Removal by age wasn't tried live, since a snapshot can't be back-dated. Page checked in the harness: the table with an old snapshot and one on the UI machine, and the **Remove snapshots older than…** dialog |
| F15.3 | Done | The diagram's hosts (`Networks.diagram`) now carry `template` and `release` (what the saved file asks for: the host's own, its network's or the site's default) and `runs` and `runs_release` (from the VM's `tpl-` tag, or null when it isn't deployed, adopted or known). Under the host's name the panel shows "Runs NixOS 26.05 (nixos-2605)", or that its template isn't recorded yet, or what it gets once deployed. When the file and the VM differ, a "Move pending: nixos-2605 → nixos-2611" notice says that a deploy stops for the host. For admins it has **Move to nixos-2611…**, which asks for the host's name and a fresh code (`ConfirmDialog`) and is disabled while the draft has unsaved changes. The new run kind is `template-move` (`move-template.yaml -e network -e host`, under the network lock): admin, with the code asked again (`access.py`), and the typed host name (`confirm-host`). Before it starts, `Template.move_guard` reads the run's own files (the selected release) and Proxmox. It refuses a host that isn't deployed, one not adopted yet, and one the release already has on the template it runs ("make and select a release" first). Runs of it, like destroys and template builds, have no **Run again**. Tests: `MoveApi` and `DiagramApi` in `test_ui_server.py`. Checked in the harness with a fake Proxmox where `lab.router` runs `nixos-2605` and `lab.yaml` asks for `nixos-2611`. No move was started from the page |
| F15.2 | Done (Pin current hosts done in F15.8) | The editor's form (`Editor.tsx`, and the host panel beside the topology, through `HostFields`) has `template` as a select on the network and as an advanced field on each host. The select lists the templates declared in the branch's `site/templates.yaml` (`GET /api/schema` now gives `templates` and `default_template`), and when empty it shows "default (nixos-2605)", or the network's template on a host ("nixos-2611, the network's"). A name the file has that isn't declared stays in the list, and the checks flag it. Validation (`/api/validate`, and the preview) now also gives `template_changes`, `[{host, old, new}]`. The review drawer lists them under "Template changes", with the note that each needs a move and that a deploy stops at such a host until then, and doesn't repeat them as warnings. **Found and fixed:** adding a plain key before a mapping (here `network.template` before `dhcp`) put it between `dhcp` and the comment above it, because ruamel keeps that comment at the end of the key before. The editor now moves those comment lines to the new key, and a delete hands them back, so adding and then removing a key gives the original text. **Moved to F15.8:** **Pin current hosts**. It applies when the site's default changes, and no page edits `site/templates.yaml` until the Site settings page (F15.8) or making a template the default (F15.6/F15.7), so it goes there with the change it answers. Tests in `test_ui_server.py` and `test_ui_editor.py`. Checked in the harness: the real app on a fixture repository behind a proxy that adds a session, with a script that picks `nixos-2611` for `lab` and opens the review |
| F15.1 | Done | The Templates page (`#/templates`; `#/template` still opens it) has one card per template in the selected release's `site/templates.yaml`, ordered by release. Each card shows: the state (`template_state`, read from the VM's notes), pin and date, expected end of life, VM, build and check times, the hosts on it (`tpl-` tags; a "move pending" badge when the host's file asks for another), and the hosts asking for it (from the files; move pending, not deployed yet, or not adopted). Below the cards: hosts not adopted, templates hosts run that are no longer declared, prerequisites, and the ISOs with their template. `GET /api/templates` replaces `/api/template`. Runs take a `template`: `template-build` passes `--template` and gains `rebuild` (`--rebuild`; confirming it means typing the template's name and giving a fresh code), and the new admin run kind `template-check` (`check-template.yaml`, `adopt` for an unrecorded template). The guards are per template: a foreign VM is refused, a failed build can be built again, a rebuild needs the VM, and a check needs a template. Server tests in `test_ui_template.py` (`Cards`, `TemplateArguments`, `BuildApi`). The page was checked in a headless harness (a stub server serving `Template.status()` output from the test fakes) in light and dark, at 400px, as a viewer, and with Proxmox unreadable. Before this story, the UI machine got phase 5's code (`ui-host.yaml`, `1fca833`, generation 11 → 12 for the GRUB change, UI up) |
| F14.13 | Done | **Live (throwaway `test` network, 2026-12-21/22):** each moved from 26.05 to 26.11 in place: a webserver (`test-web`, F14.5–F14.7), an OpenBao (`test-bao`, F14.6, unsealed after the reboot), and a postgres with a data disk (`test-db`, VM 904, 5 GB): PostgreSQL stopped for its snapshot, 17.12 before and after, a row written before the move still there. Failures rolled back automatically, each keeping its snapshot: forced before and after the switch (F14.8), and a real one, `test-bao`'s GRUB on the wrong disk (F14.11, fixed). Snapshots rolled back for `test-web`, `test-bao` and `test-db` (F14.9). The UI machine's move on a throwaway (F14.12). **Found and fixed:** after `test-db`'s move PostgreSQL warned that its databases were made with collation 2.42 and glibc now provides 2.44; `roles/postgres/tasks/after-reboot.yml` now reindexes each such database and refreshes its collation version (`postgres` and `template1` on the second try, warning gone). `roles/README.md` documents `<type>_move_quiesce` and `after-reboot.yml`; `roles/postgres/README.md` the move. **Phase 5 done** |
| F14.12 | Done | `ui-host.yaml -e nixos_update=true` / `-e template_move=true` (one at a time, only for an existing machine, not with `ui_host_check_only`). The first play also checks the target template is checked and both disks can be snapshotted. The configure play's steps moved to `tasks/ui-host-configure.yml`; a move runs `tasks/ui-host-move-prepare.yml` (MAC check, no unfinished move, `move_plan` from the machine's record against `template:` in its settings, which must match the flag, and `check-eval.sh … ui-host`), then the shared `move-build.yml`, two new plays run `move-snapshot.yml` and the switch block (`move-switch.yml`, `move-verify.yml`, rescue `move-rollback.yml`), then `move-finish.yml` and the install step. The shared files now take a machine without a role: `move_deploy_tasks` (a tasks file in place of `host_deploy`), `move_quiesce_services` (`[nixlab-ui]`, so the UI is stopped for the snapshot), `move_verify_more` (`tasks/ui-host-verify.yml`: the service on 127.0.0.1, the HTTPS login page when it has a certificate, the network repository and its selected release), `move_rollback_command` (empty: the messages say `qm rollback`); the role checks are skipped when there's no role. The UI machine's `vm` gets `type: ui-host`. Tests in `tests/test_move.py` (`UIMachine`), `test_ui_host.py` and `test_state_version.py` follow the new file. **Live (throwaway UI machine VM 904 at 192.168.1.91, scratch settings and networks, no certificate):** set up on `nixos-2605` (adopted); `nixos_update=true` pinned it to `9412c28` (5 min 8 s, snapshot with `nixlab-ui` stopped, checks passed); with `template: nixos-2611`, `nixos_update=true` was refused as a move; `template_move=true` moved it to 26.11 (7 min 43 s), checks passed, the UI answers. The virtualenv needs nothing: it was made from `/run/current-system/sw/bin`, so its Python followed the system (3.13.15 → 3.13.18); `configuration.nix` keeps it on 3.13. VM 904 destroyed afterwards |
| F14.11 | Done | `-e nixos_update=true` is a move to the same template (F14.2's `move_plan`: `update`, or `pin` for an adopted host). `-e host=all -e nixos_update=true` (`-e hosts=all` works, with Ansible's warning about the reserved name) runs `playbooks/tasks/move-all.yml` in the first play, under its network lock: `move_update_plan` picks, from the VMs' notes, the hosts behind their template's pin or on their channel, in `network_config_move_order` (the deploy order reversed: dependents first, openbao late, the router last); a host whose file asks for another release refuses the run; missing or unrecorded VMs are left out, with why. Each host is then `move-template.yaml -e host=<h> -e nixos_update=true -e nixlab_lock=false` in turn (`move-all-host.yml`), its outcome shown, and none after a failure. Separate runs, because the move's plays would otherwise build and snapshot every host before switching any. Tests in `tests/test_move.py` (`UpdateAll`). **Live (`test` network):** refused without `nixos_update` and while `test-web`/`test-bao` asked for `nixos-2611`; with `nixos-2605`'s pin moved to `9412c28` (2026-12-20) in the scratch site: a forced failure stopped at `test-web` (rolled back), "Not tried: test-bao, test-router"; then `test-web` updated, and `test-bao`'s switch failed: **found and fixed**, `common.nix` installed GRUB on `/dev/sda`, which on that boot was its data disk (a new pin updates GRUB, so a switch reinstalls it); the rollback put it back on generation 2, unsealed. GRUB now goes on `/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi0` (present on every VM, root disk or not first), so every host gets a new generation on its next deploy. Then `test-bao` and `test-router` updated (router last, 7 min 30 s), `test-web` skipped as current; a final run found nothing to update |
| F14.10 | Not needed | F1.5 showed that a disk grows with a snapshot present |
| F14.9 | Done | `move-template.yaml -e rollback_snapshot=<name>`: the move's plays end at once, and a last play runs `playbooks/tasks/move-snapshot-rollback.yml`: the VM exists under its name, the snapshot is one of its `nixlab-pre-*` move snapshots (anything else is refused, unchanged), `proxmox_snap` rolls back, the VM (stopped by the rollback) is started, found (`placement.yml`) and MAC-checked. Since the snapshot is taken after step 2, `/etc/nixos.pre-move` is put back (found in F14.5). Then the record is rewritten from the restored `nixpkgs.json` (or, on a channel, the restored `tpl-` tag and `nixos-version`): the notes' `nixpkgs:` line and the `tpl-` tag (`template-record.yml`), and the `nixlab-moved:` line goes if it names this snapshot (`clear_move`). The role's after-reboot steps run (OpenBao unseals), then the checks a rollback can make: units, release, revision, listeners. The role's own `verify.yml` needs the facts a deploy sets, so it's left out (`move_verify_role: false`) and the run points to `verify-network.yaml`. The snapshot is kept. Tests in `tests/test_move.py` (`SnapshotRollback`). **Live:** `test-web` moved to 26.11 (`nixlab-pre-nixos-2611-202612220157`), then rolled back in 43 s: 26.05 at generation 2, `/etc/nixos` as before, tag `tpl-nixos-2605`, notes `nixpkgs: template=nixos-2605 …` and no `nixlab-moved:` line. `test-bao` (moved in F14.6) rolled back to its snapshot: 26.05, unsealed by its after-reboot steps, record rewritten |
| F14.8 | Done | `move-template.yaml`'s last play: a block of step 4 (`move-switch.yml`), step 5 (`move-verify.yml`) and a stop on any problem, whose rescue is `playbooks/tasks/move-rollback.yml`; step 6's record (`move-finish.yml`) comes after the block, so a failure there doesn't undo a move that passed its checks. The rollback notes what broke, then (never `nixos-rebuild --rollback`) checks that `system-<N>-link` is still the system the move started from, `nix-env --switch-generation N` only if the profile moved, and runs generation N's own `switch-to-configuration switch` (exit 4, units that failed, is left to the checks); puts `/etc/nixos.pre-move` back; reboots only if `/run/booted-system` isn't that system, then the role's after-reboot steps; checks again against the release and revision it ran before (`move_plan` now gives `from_rev`); and always fails the run: either "back on generation N … passes its checks", or "still fails its checks" with the snapshot and `-e rollback_snapshot=` as the way back. `-e move_force_failure=before-switch|after-switch` fails step 4 on purpose, for testing. Tests in `tests/test_move.py` (`Rollback`: the switch-back script runs against a fake profile, after a switch, before it, and with a generation that isn't the one recorded). **Live (`test-web`, rolled back to 26.05 by hand first):** `before-switch` (1 min 22 s): still generation 2, no reboot (uptime kept counting), `/etc/nixos` back, checks passed, run failed with the snapshot named; `after-switch` (3 min 27 s): switched to 26.11 and rebooted, then back to generation 2, rebooted onto 6.18.52, checks passed, no `/etc/nixos.pre-move` or GC root left, tag still `tpl-nixos-2605` (no record written). Its notes still said `nixos-2611`, from the earlier rollback by hand to a snapshot: F14.9's case |
| F14.7 | Done | `playbooks/tasks/move-verify.yml` (step 5, also for step 7's rollback, given the release and revision to expect) only reads and returns `move_problems`: failed units once `systemctl is-system-running --wait` returns (or the state, if still not running after 5 minutes), `nixos-version` and `--revision` against the target, `stateVersion` against `/etc/nixos.pre-move`'s, unexpected listeners against the role's `ports.yml` (as `network_verify` does), and the role's own `verify.yml` (its failure caught as a problem). The app settings health URLs live in each role's `configure.yml`, so the roles' `verify.yml` (which check the service answers) stand in for them. `move-finish.yml` (step 6) stops on any problem (F14.8 turns that into the rollback), then writes the record (`template-record.yml`: `tpl-` tag and `nixpkgs:` line) and a `nixlab-moved: from=… to=… date=… snapshot=…` line (`record_move`, `recorded_move`), removes `/etc/nixos.pre-move` and the `nixlab-move` GC root, keeps the snapshot and prints `qm delsnapshot <vmid> <snapshot>` for later. Tests in `tests/test_move.py` (`Verify` runs the problem list in Ansible with each failure; `Finish`). **Live (`test-web`, rolled back to 26.05 by hand first):** the whole move in 3 min 9 s, checks passed; tags `tpl-nixos-2611`, notes `nixpkgs: template=nixos-2611 release=26.11 rev=1fbe61b…` and `nixlab-moved: from=nixos-2605 to=nixos-2611 date=2026-12-22 snapshot=nixlab-pre-nixos-2611-202612220132`; no `/etc/nixos.pre-move` or GC root left; generations 1–3 kept |
| F14.6 | Done | `roles/openbao/tasks/after-reboot.yml`: reads the unseal keys from `secrets/` if the run hasn't already (a rollback may come without them), then `unseal.yml`, which is now shared with `restart.yml`: wait for the API, unseal with the threshold's keys if sealed (`no_log`, no token), wait until active. `CALLS` unchanged (no token is sent). **Live:** a throwaway `test-bao` (VM 903, 5 GB data disk) deployed on `nixos-2605`, then moved to `nixos-2611` (5 min 17 s): after the reboot "Unseal OpenBao" ran, and it runs 26.11 (kernel 6.18.70) with OpenBao 2.7.4 active and `sealed: false` |
| F14.5 | Done | `playbooks/tasks/move-switch.yml`, its own play after the snapshot: `host_deploy` again with `nixos_base_switch_result` (the build's result), so the role's own steps after a switch run as usual; `switch.yml` skips its app settings health check (with its `--rollback`) and its record during a move. Then `ansible.builtin.reboot` (with `search_paths: /run/current-system/sw/bin`, since NixOS has no `/sbin/shutdown`), a check that both `/run/booted-system` and `/run/current-system` are the built system, and the role's `tasks/after-reboot.yml` if it has one. **Found and fixed:** the first live run switched to 26.11, then lost Ansible: interpreter discovery had found `/run/current-system/sw/bin/python3.13`, which 26.11 doesn't have. The inventory (`network_config`'s routers and deploy hosts) and `ui-host.yaml` now give `/run/current-system/sw/bin/python3`, which `common.nix` installs on every VM and the template. **Found, for F14.9:** the snapshot is taken after step 2, so rolling back to it brings `/etc/nixos` back mid-move (the target's `nixpkgs.json`, with `/etc/nixos.pre-move`); the rollback must put `/etc/nixos.pre-move` back. Tests in `tests/test_move.py` (`Switch`). **Live (`test-web`):** rolled back to its snapshot by hand after the first try, then a whole move (2 min 36 s): 26.11 at generation 3, kernel 6.18.52 → 6.18.70, hostname now `test-web` (F13.7's note), `stateVersion` still 26.05, no failed units, the site answers 200 |
| F14.4 | Done | `playbooks/tasks/move-snapshot.yml`, in its own play after the build: requires the build's result, reads `<type>_move_quiesce` from the role's `defaults/main.yml` (under its own name, so nothing else of the role's loads): `[postgresql]`, `[gitea]`, `[garage]`, `[nats]` for those four roles, none elsewhere (crash-consistent). Stops those services, runs `sync`, and takes a disk-only snapshot (`proxmox_snap`, `vmstate: false`) named `nixlab-pre-<template>-<YYYYMMDDHHMM>` (`move_snapshot_name`, UTC, the template's name shortened to fit Proxmox's 40 characters), described with both templates and releases, the generation and the run. The services start again either way; if the snapshot failed, `/etc/nixos` is put back (`move-restore-etc.yml`, now shared with the build's rescue) and the run stops. The run prints the snapshot and how to roll back to it. Tests in `tests/test_move.py` (`Snapshot`). **Live (`test-web`):** `nixlab-pre-nixos-2611-202612220057`, `vmstate 0`, "before moving test-web from nixos-2605 (26.05) to nixos-2611 (26.11), generation 2. Run terminal." Removed afterwards, and `/etc/nixos` put back by hand, since the switch comes next |
| F14.3 | Done | `playbooks/tasks/move-build.yml`, after the preflight: reads the generation the system profile points at (`system-<N>-link`; anything else stops) and the running system's path (`move_generation`, `move_from_system`), copies `/etc/nixos` to `/etc/nixos.pre-move`, writes the target's `nixpkgs.json`, and runs `host_deploy` with `nixos_base_build_only` (and `nixos_base_template_wanted` the target), which ends the host's play after the build. Its rescue puts `/etc/nixos.pre-move` back, removes the `nixlab-move` GC root and stops with the failed task and the end of its stderr. The preflight now refuses a VM with `/etc/nixos.pre-move` (a move that stopped partway), checked before the VM's record is read, since that move may have written the target's `nixpkgs.json`. Tests in `tests/test_move.py` (`Build`; the generation script runs against a fake profile). **Live (`test-web`):** built `…-nixos-system-test-web-26.11.20261220.1fbe61b` in 2 min 48 s, held as `nixlab-move`, with only `nixpkgs.json` differing from the copy; still on generation 2 and 26.05. A second build gave the same path. A rerun was refused by the unfinished-move guard. With a wrong NAR hash for `nixos-2611`, the fetch failed, the rescue put `/etc/nixos` back (`nixos-2605`) and removed the GC root, and the VM was untouched |
| F14.2 | Done | `playbooks/move-template.yaml` (network lock, files and inventory as `deploy-host`), then `tasks/move-preflight.yml`, which only reads: the VM exists with its name (never cloned); the target template is checked (decision 13; `-e template_unchecked=true` from a terminal); every disk is on LVM-thin, ZFS or Ceph with room on each for a full copy of the VM's disks there (`move_disk_problems`, `vm_disks`: a snapshot grows as the VM rewrites its disks); `placement.yml` finds it and it stays at its address and bridge; the MAC check (now `nixos_base/tasks/mac-check.yml`, which `identity.yml` includes); then `move_plan` judges from the VM's own `nixpkgs.json` or `nixos-version`: a forward move within the skip rule (`skip_release_check`), an update to a newer pin (`-e nixos_update=true`), or pinning an adopted host, each wrong combination refused by name; then `scripts/check-eval.sh --template <target> <type>` (`-e move_check_eval=false` skips it, for testing). Tests in `tests/test_move.py`: every refusal, disk sizes and storage, and that the preflight has no task that writes. **Live (throwaway `test` network on `nixos-2605`, VMs 901–902):** refused the same release, an update to the same pin, an update that is a move, and a missing VM (903), each with `changed=0` on the host; with `template: nixos-2611` on `test-web` it passed (evaluation included, 33 s): "Move from nixos-2605 (26.05) to nixos-2611 (26.11)" |
| F14.1 | Done | `nixos_base_build_only` (default false): `switch.yml` builds as usual, resolves `/tmp/result` to its store path (`nixos_base_build_result`), links it as the GC root `/nix/var/nix/gcroots/nixlab-move`, says what was built, and ends the host's play (`meta: end_host`) before any switch, health check or record. `nixos_base_switch_result: <store path>` skips the build, requires a `/nix/store/<hash>-nixos-system-…` path with `bin/switch-to-configuration`, sets it as the system profile (`nix-env -p … --set`, only if the profile isn't already there) and runs its own `switch-to-configuration switch`; it refuses a change of address. Both documented in `defaults/main.yml` and the file's header. Tests in `tests/test_pin.py` (`BuildOnly`). Live use comes with `move-template.yaml` |
| F13.7 | Done | **Throwaway (2026-12-21):** a copy of `networks/examples/test.yaml` with `template: nixos-2611` on the network (VMs 901–903: router, web server, proxy), from release `2026-12-21.2` without `agent-developer.yaml`. Validation passed; the deploy linked-cloned all three from VM 9011, "Pinning the new VM to nixos-2611 (26.11, 1fbe61b)", `failed=0`. Each runs `26.11.20261220.1fbe61b (Zokor)` with `system.stateVersion = "26.11"`, two generations, no failed units; `https://web.test.home.arpa/` answered 200 through the proxy. A redeploy of `test-web` made no new generation; `test-web` rebooted and came back. **Found and fixed:** a clone copies its template's tags and notes, and VM 9011 was the first template with a record (F10.4) that hosts were cloned from, so the three hosts carried `nixlab-template` and the template's build and check lines. With that tag a VM is never destroyed with its network (F10.6). `proxmox_vm` now takes the template's own record off a new clone before its first start (`proxmox_template_record_cleared`), and `nixos_base`'s record after each switch strips it too (`template_tags_cleared`, `template_notes_cleared`), which cleaned 901–903 on a redeploy; `test-web` destroyed and deployed again came out clean ("Set tags, delete on VM 902"). Tests in `tests/test_ownership.py`. No real VM had it: only 110 and 9011 carry `nixlab-template`. `destroy-network test` then removed all three and the bridges; host keys forgotten. **Noted, not changed:** a new clone keeps the template's running hostname (`nixos`) until its first reboot: `/etc/hostname` is right, but neither 26.05 nor 26.11 sets the kernel's hostname on a switch, so this isn't new with 26.11 |
| F13.6 | Done | **Live (2026-12-21, with the user's OK):** on the UI machine, `nixos-2611` was added to the network repository's `site/templates.yaml` (pin `1fbe61b5`, NAR hash `sha256-vJFigjmX…`, 2026-12-20, the same pin F13.3 and F13.4 evaluated; `vm_id: 9011`, `vm_name` defaulting to `nixos-2611`), committed as `a95349a` and released and selected as `2026-12-21.2` (`nixlab-ui release make --select`). Then `bootstrap.sh --template nixos-2611 --from-iso build/nixos-installer-nixos-2611-ggkff4xvkx1l.iso`, run as `nixlab` with the service's environment, uploaded the ISO, installed VM 9011 and checked it (clone at 999, destroyed after) in 7 min 48 s. VM 9011: tags `nixlab-template;tpl-nixos-2611`, notes `release=26.11 rev=1fbe61b… built=2026-12-21 run=terminal iso=nixos-installer-nixos-2611-ggkff4xvkx1l.iso` and `nixlab-template-checked: 2026-12-21 run=terminal` |
| F13.5 | Done | **Live (2026-12-21, with the user's OK).** The UI machine first got this branch's code with `playbooks/ui-host.yaml` (no new generation; still generation 11). Its first try stopped at the settings check: `bootstrap.sh` ran bare `python3`, which the UI service doesn't have, so a template build from the UI machine had never worked. `bootstrap.sh` now also puts `../venv/bin` (the UI's venv, beside the code) on `PATH`, like `run-tests.sh` and `check-flake.sh`. Then `bootstrap.sh --template nixos-2611 --iso-only`, as `nixlab` with the service's environment and disk use sampled every 5 s, built `nixos-installer-nixos-2611-ggkff4xvkx1l.iso` (1.4 GiB) in **17 min 25 s** (2 vCPUs, 4 GB). Root disk (`/nix`, 20 GB): 3.8 GiB used before, **peak 10.6 GiB** (+6.8 GiB, 54%), 2.5 GiB after the clean-up's garbage collection (5.2 GiB freed). Data disk (`/var/lib/nixlab`, 59 GB): 0.8 GiB before, peak and after 2.3 GiB (the ISO in `build/`). The root disk has room, so decision 17's fallback isn't needed |
| F13.4 | Done | Catalogues are `roles/<type>/app-settings-keys.<release>.json` (with `release` inside). `scripts/app-settings-keys [--template <name>] <type>` reads the application's reference from the template's pin (`nixos_templates.py template-env`, `fetchTarball` with its hash) instead of `flake.lock`; for `nixos-2605` it reproduces the three existing catalogues byte for byte, now `*.26.05.json`. Made from the scratch `nixos-2611` pin: `*.26.11.json` (gitea 28.5.0, Grafana 13.3.3, PostgreSQL 17.12). The validator checks a host against its template's release's catalogue (`_Checker.host_release`, `app_settings_catalogue`), else the newest one with a warning naming the command to make it; the spec (and the UI's schema) carries the newest. The version check moved from `check-flake.sh` to `check-eval.sh`, which compares each catalogue of a template's release with that pin's package. Tests in `tests/test_app_settings.py` (`CataloguePerRelease`; the validation tests now pass the site's templates) and `tests/test_host_types.py` (a catalogue for the default template's release). Found on the way: gitea on 26.11 doesn't know `[migrations] ALLOWED_DOMAINS` or `ALLOW_LOCALNETWORKS`, which the validator now warns about for a gitea host on a 26.11 template |
| F13.3 | Done | Against a scratch copy of the site with `nixos-2611` added (`scripts/template-pin nixos-26.11`: `1fbe61b`, 2026-12-20), only gitea failed: 26.11's module refuses `services.gitea.settings.server.DOMAIN`, which upstream replaced with `ROOT_URL` (already set). `roles/gitea/templates/gitea.nix.j2` keeps `DOMAIN` before 26.11 with `lib.versionAtLeast config.system.nixos.release "26.11"` and a comment, so gitea's 26.05 derivation is unchanged (`d298938`). The nixos-module skill drops "The channel is `nixos-26.05`" and documents the pattern and the check (`76cab14`). `check-eval.sh` now prints NixOS's evaluation warnings for passing hosts (only lldap's own `force_ldap_user_pass_reset` warning, on both releases), keeps its files with `CHECK_EVAL_KEEP=1`, and checks the UI machine too, as the type `ui-host` (`ui-host/configuration.nix.j2`, stand-ins in `scripts/check-eval/ui-host.yml`). **Run:** all 12 types and `ui-host` evaluate on `nixos-2605` and on `nixos-2611` |
| F13.2 | Done | The Tests tab's **Host types on each template** (`test-eval` in `ui/server/runs.py`, `ui/web/src/Admin.tsx`, `Runs.tsx`; `tests/test_ui_runs.py`; `ui/README.md`). Without `--template`, `check-eval.sh` now checks every template `site/templates.yaml` declares; the evaluation moved to `scripts/check-eval/evaluate.sh`. The Tests tab's scripts didn't find Python on the UI machine, whose service has no `python3` on its `PATH`: `check-eval.sh`, `run-tests.sh` and `check-flake.sh` now also look in `../venv` (the UI machine's virtualenv, beside the code), and `check-eval.sh` takes `ansible-playbook` from beside it. **Run (2026-12-21):** on the UI machine, as `nixlab` with the service's `PATH` and the selected release, from a temporary copy of the branch (removed afterwards): all 12 types evaluate against `nixos-2605` with native Nix, giving the same derivations as in Docker here, in 4½ minutes |
| F13.1 | Done | `scripts/check-eval.sh [--template <name>] [<type>...]`: `playbooks/check-eval.yaml` renders one stub host per type from `scripts/check-eval/eval.yaml` (a never-deployed isolated network, VMs 9901–9912, with its upstream `eval-upstream.yaml`) into a temporary folder, as a deploy writes `/etc/nixos`: the role's defaults, nixos_base's templates, `state-version.nix` and `nixpkgs.json` from the template, a stub `hardware-configuration.nix` and root certificate, and stand-ins for what a deploy learns (`scripts/check-eval/facts.yml`: address, SSH CA, host certificate, TLS root, OpenBao client, and the two per-type facts from secrets). The site's own `site/` files are used (`-e network_config_dir`, so the UI machine's selected release doesn't hide them). The pin is fetched and checked against its hash, then each host's `config.system.build.toplevel.drvPath` is evaluated (`scripts/check-eval/eval.nix`), with native Nix or in `nixos-lab:nix`. `tests/test_check_eval.py` requires one valid stub host per `HOST_TYPES`; the host-types skill names it. **Run (2026-12-21, Docker):** all 12 types evaluate against `nixos-2605` (`cf9d2fb`) in about a minute; a deliberately broken option in a copy of the nats role fails with NixOS's own message, an unknown type or template is refused by name |
| F12.4 | Done | **Live (2026-12-21, with the user's OK):** before the run, no VM's disk used `base-110-disk-0` (the `home` and `agent-developer` VMs are full clones), so nothing depended on VM 110. `./bootstrap.sh --template nixos-2605 --rebuild` (network files: the selected release without `agent-developer.yaml`) built the ISO `nixos-installer-nixos-2605-7sff6fc9glcw.iso` (same store hash as before), installed and checked at 998, destroyed the old VM 110, full-cloned 998 to 110 and converted it, and destroyed 998. VM 110's notes: `built=2026-12-21 … iso=nixos-installer-nixos-2605-7sff6fc9glcw.iso`, checked 2026-12-21; cloud-init on `ide0`. The clean-up removed the old-named `nixos-installer-7sff6fc9glcw.iso` from `build/` and Proxmox, as F11.6 intends. Afterwards `validate-network` passed for `home`, `lab` and `workstation-lab` (the latter two have no VMs yet), and `verify-network -e network=home` on the UI machine found every `home` host up and unchanged (`changed=0`); its only problems were `state-version.nix` missing on `openbao`, `ws` and `gitea`, which hadn't been deployed since phase 3. Those three were then redeployed from the UI machine (with the user's OK): each was adopted with no new generation and the same system path (`openbao` generation 8, `ws` 13, `gitea` 12); OpenBao wasn't restarted and stayed unsealed. `verify-network -e network=home` then passed for all four hosts |
| F10.5 | Done | Decision 13 in `template_proxmox_errors`: a template that new hosts are cloned from, or that hosts would move to (an existing VM whose notes' `template=` differs from what it now resolves to), must be checked or stale (`nixos_templates.template_state`), else an error naming the template, its state and the fix. A change of default is caught as the moves it makes; hosts staying on an unchecked template, and unrecorded VMs being adopted, aren't affected. `-e template_unchecked=true` (passed by `network_config`'s Proxmox comparison; the UI never sets it) turns the rule off. Tests in `tests/test_network_templates.py`. **Live:** the selected release's `home`, `lab` and `workstation-lab` (without `agent-developer`) validate against Proxmox; `lab` and `workstation-lab` have hosts still to create from the now-checked `nixos-2605` |
| F10.4 | Done | **Live (2026-12-21, with the user's OK):** `check-template.yaml -e template=nixos-2605 -e adopt=true` linked-cloned VM 110 to 999, found NixOS 26.05 at `cf9d2fb`, no `state-version.nix`, no failed units, and built the configuration against the pin; it destroyed 999 and wrote VM 110's tags `nixlab-template;tpl-nixos-2605` and notes `nixlab-template: nixos-2605 release=26.05 rev=cf9d2fb… built=unknown run=terminal iso=unknown` and `nixlab-template-checked: 2026-12-21`. VM 110's disk was not touched. No VM at 900 or above remains |
| F10.6 | Done | A VM tagged `nixlab-template` or `nixlab-template-check` is never an orphan, never destroyed with a network (`_vm_summary`'s `template_vm`, skipped by `network_config_ownership` and `network_config_destroy_order`) and never counted as a linked clone (`ui/server/proxmox.py`). `create-template.yaml` reads what is at the template's ID with `template_state`: a failed build is replaced without asking; a template build needs `--force`; a VM that is foreign or unrecorded (untagged) is never replaced, naming `-e adopt=true` for an unrecorded template. So `bootstrap.sh --force` for `nixos-2605` refuses until VM 110 is adopted (F10.4). **Live:** building `trial` again without `--force` refused before touching VM 900 |
| F10.3 | Done | `playbooks/check-template.yaml` (template lock): refuses a template that isn't built (or, with `-e adopt=true`, isn't unrecorded), replaces a leftover check VM tagged `nixlab-template-check` and refuses any other VM at the check ID; linked-clones the template to `template_check_vm_id` at the template build address; on the clone requires the pinned release and revision, the template's `state-version.nix` (none, when adopting), no failed units; writes `state-version.nix`, `nixpkgs.json` and `common.nix` as a first deploy would, fetches the pin and runs `nixos-rebuild build -I nixpkgs=<store path>`. Failures are caught in `rescue:`, so the last play always destroys the check VM (unless `-e keep=true`) and forgets its host key before reporting; a pass writes `nixlab-template-checked:`. `proxmox/bootstrap.yaml` runs it after every build. **Live:** `bootstrap.sh --template trial` (VM 900, scratch site files) built the template, tagged it, wrote the build line, passed the new revision check (F10.1 proven) and the check; VM 999 gone. With the scratch pin changed, the check failed at the revision, destroyed VM 999 and left the notes alone. VM 900 kept for F10.6 and F12.2 |
| F10.2 | Done | `template_state(template, vms, in_use)` in `nixos_templates.py`: `declared` (no VM), `failed` (tagged `nixlab-template`, not a template), `foreign` (neither: someone else's VM, never touched), `unrecorded` (a Proxmox template with no build record: VM 110 today, unchecked until adopted), `built` (recorded, not checked; also an unchecked older build), `checked`, `stale` (checked, from an older pin than the file's). `usable` only for checked and stale; `in_use` passed through. A test per state |
| F11.6 | Done | `iso_clean_plan` (in `nixos_templates.py`) keeps, per template, the newest ISO recorded for its current pin and the one its VM's notes say it was built from; every other `nixos-installer-*.iso` goes, from `build/` (with its `.json`) and from Proxmox's ISO storage; other files are never touched. `proxmox/clean-isos.yaml` (lock `iso`) carries it out and lists what it kept and removed. `bootstrap.sh --clean`, and every successful ISO build (`--iso-only` only when it has Ansible and the token), run it and then `nix-collect-garbage --delete-older-than 14d` (natively, or in the build container's store volume). **Live:** `--clean` with the scratch site kept the only installer ISO (`trial` was built from it), removed nothing, and freed 4.3 GB in the container's store. **F11 done** |
| F11.5 | Done | `iso_build_min_free_gb: 10` and `nix_build_min_free_gb: 8` in `proxmox/defaults.yaml` (schema: advanced). Before building, `bootstrap.sh` runs `iso_tool.py space build <store>`, where the store is `/nix` natively (else `/`) or Docker's data directory for the container; below either it stops, naming `--clean`. Tests with stubs |
| F11.4 | Done | `bootstrap.sh --from-iso <iso> [--allow-unknown]` builds the template from an existing ISO, without Nix: `scripts/iso_tool.py from-iso` refuses an ISO whose `.json` records another pin (naming both), and one with no record unless `--allow-unknown`; then `proxmox/bootstrap.yaml` with that ISO. Tests with stubs |
| F11.3 | Done | `bootstrap.sh --iso-only` builds while holding `.locks/iso.lock` alone (`flock`, compatible with the lock plugin's) and stops; `--upload-only <iso>` runs `proxmox/upload.yaml` (lock `iso-upload`, then `upload-iso.yaml`), needing only Ansible and the Proxmox token, no Nix. Only the stages that build check for Nix or Docker. Tests run `bootstrap.sh` in a scratch copy with stub `nix` and `ansible-playbook` (`tests/test_bootstrap_stages.py`) |
| F11.2 | Done | `nixlab_lock.py` kinds `iso` (`iso.lock` exclusive: building ISOs, clean-up), `iso-upload` (shared) and `template-build` (`template.lock` exclusive plus `iso.lock` shared), which `proxmox/bootstrap.yaml` now takes; `check-template.yaml` keeps `template`. An ISO build doesn't block network runs. Messages name what holds `iso.lock`. Lock tests |
| F11.1 | Done | `scripts/build-iso` names an ISO `nixos-installer-<template>-<store hash>.iso` when it builds for a template (the old name without one) and writes `build/<iso>.json` (`template, release, rev, narHash, code_commit, built, run, size`) with `printf`, since the Nix image has no Python or jq. The ISO and its record are written under a temporary name and moved in once complete. `bootstrap.sh` passes the template, release, code commit and run into the container. Tests with a stub `nix` |
| F12.3 | Done | `Proxmox.linked_clones(template_id, template_name)` lists only VMs on the template's base disk (`base_disk: true`) or tagged `tpl-<name>`, no longer every `nixlab` VM, and reports the template disk's storage type (`api.storage(<storage>)`). `Template.guard`: on `lvmthin` a rebuild is allowed whatever was cloned (the run's typed name stays); on other storage it is refused only while VMs use the base disk, naming them. Tests per storage type with the fake API |
| F12.2 | Done | `bootstrap.sh --rebuild` runs `proxmox/rebuild.yaml` (lock `template-build`): with `-e template_rebuild=true`, `tasks/template.yml` points the build at `template_build_vm_id` (`build-<name>`, keeping `target_vm_id`/`target_vm_name`); create, install and check run there (the check clones it to 999). Only then: require a checked scratch build, refuse an untagged VM at the template's ID, destroy the old template, full-clone the build to the template's ID, convert it, require its record (pin, check, tag), destroy the scratch build. A failure before the destroy leaves the old template. `--force` and `--rebuild` don't combine. **Live:** throwaway template `trial` (VM 900) with a linked clone (VM 901, booted at 192.168.1.240): `--rebuild` built and checked at 998, replaced VM 900 (new record, `iso=nixos-installer-trial-…`, checked), 998 gone; VM 901 stopped and started, and still boots |
| F12.1 | Done (in F6.2) | `template_build_vm_id: 998` and `template_check_vm_id: 999` in `proxmox/defaults.yaml` and the schema; the loader and the network checker keep them clear of every host and template, and apart |
| F10.1 | Done | `create-template.yaml` tags the new VM `nixlab-template;tpl-<name>`. `install-nix.yaml` now also requires `nixos-version` to be the template's release and `--revision` its pin, then, just before converting, writes `nixlab-template: <name> release=… rev=… built=<date> run=<run> iso=<iso>` into the notes (`record_template_build`, which also drops an earlier check). A passed check writes a separate `nixlab-template-checked: <date> run=<run>` line (`record_template_check`), so the two `run=` don't share a line; `recorded_template` reads both. UI runs pass `NIXLAB_UI_RUN` (the lock callback already owns `NIXLAB_RUN_ID`); a terminal run records `terminal`. Tests in `tests/test_template_states.py`; proven live with F10.3's throwaway build |
| F9.1 | Done | `common.nix` reads `./nixpkgs.json` only if it exists; then, under `lib.mkIf (pin != null)`: the same `fetchTarball` (archive URL, `sha256 = narHash`), `nix.nixPath = [ "nixpkgs=<that path>" "nixos-config=…" ]`, `nix.channel.enable = false`, `system.nixos.revision` and `versionSuffix` (`.<date>.<rev7>`). Without the file nothing changes (the adopted hosts above kept their store paths). Text tests in `tests/test_pin.py` |
| F9.2 | Done | `nixos_base` writes `/etc/nixos/nixpkgs.json` (`nixpkgs_record`) before `common.nix` when `template-check.yml` decided `pin`, i.e. on a new clone's first deploy. Adopted hosts and the UI machine get none |
| F9.3 | Done | `switch.yml` reads the pin, evaluates `nixpkgs_fetch_expr` with `nix-instantiate --eval --read-write-mode --json` (a store path only if the hash matches), links `/nix/var/nix/gcroots/nixlab-nixpkgs` to it, and passes `-I nixpkgs=<store path>` to the build and to both switches. **Live:** destroyed the throwaway `test-web` and deployed it again: "Pinning the new VM to nixos-2605 (26.05, cf9d2fb)"; it reports `26.05.20260918.cf9d2fb` with revision `cf9d2fb…`, `NIX_PATH` and the GC root point at the same source; a manual `sudo nixos-rebuild switch` built the identical system (no new generation); notes `rev=cf9d2fb…` (pinned); a further deploy carried on as `deploy`, no new generation |
| F9.4 | Not needed | Only required if F1.4 had failed; F1.4 passed (the isolated LAN and the DMZ both fetch from GitHub and the cache). Left for a site whose VMs can't |
| F8.6 | Done | `ui-host.yaml` goes through the same `identity.yml` and `switch.yml`, so it checks the UI machine against its template and records the tag and notes; it passes `nixos_base_new_clone: false`, so even a new UI clone is adopted, not pinned (3.13). `template:` in `ui-host/settings.yaml` (checked against `site/templates.yaml` by `ui_host_errors`, default the site's) chooses what a new UI machine is cloned from. **Live (throwaway UI machine, VM 904 from scratch):** `state-version.nix` written (`26.05`), tagged `tpl-nixos-2605`, noted `rev=channel:cf9d2fb…`; the run then stopped at the code install's guard because these edits weren't committed yet (expected). The second run, with them committed, completed (`failed=0`): "Adopting the VM as nixos-2605", no new generation, the record unchanged, `nixlab-ui` active |
| F8.1 | Done | `template_deploy_action(recorded, wanted, nixos_version, new_clone)` in `nixos_templates.py`: `deploy` (same release and revision), `retag` (same pin, another template's name), `pin` (a new clone, no record, on the template's release), `adopt` (no record, on the template's release), or `stop` with a reason: `older` (`-e nixos_update=true`), `newer` (never backwards), `release` (a move, or backwards), `adopt` (no record, another release), `unknown`. Revisions are ordered by the pin's date. Every row tested (`tests/test_deploy_action.py`) |
| F7.4 | Done | `common.nix` imports `./state-version.nix` and no longer sets `system.stateVersion`. Every writer of `common.nix` writes the file first (F7.1–F7.3). **Live:** redeploying the throwaway test network (VMs 901–903): the router and the proxy got `state-version.nix` (`26.05`) in the same run, and all three systems are the same store paths as before (no new generation). The throwaway UI machine (VM 904, F8.6) got the file on its first run and made no new generation on its second |
| F7.5 | Done | `network_verify` reads `nixos-version` and `state-version.nix` and notes a problem (`state_version_problem`) when the stateVersion is newer than the release, the file is missing or doesn't set it. **Live:** with `test-web`'s file edited to 26.11, `verify-network` failed naming it; put back, it passed |
| F7.1 | Done | `install-nix.yaml` writes `/mnt/etc/nixos/state-version.nix` with the template's release (`state_version_nix`, in `nixos_templates.py`) before `nixos-install`, so every clone of a template built from now on has it. Inert until F7.4 |
| F7.2 | Done | `roles/nixos_base/tasks/state-version.yml`, included before `common.nix` is written: keeps an existing file whatever it says; on a VM without it, writes `26.05` only if `nixos-version` is 26.05, else stops for the host unchanged (`state_version_action`). Tested in a play with a stand-in `nixos-version` (written once, never overwritten, stops without writing). **Live:** redeploying the throwaway `test-web` (VM 902) wrote `{ system.stateVersion = "26.05"; }` and made no new generation |
| F7.3 | Done | `ui-host.yaml` includes the same task before it writes `common.nix` |
| F6.5 | Done | `host_deploy` resolves the host's template (`nixlab_template(vm.template)`, so host → network → default) into `host_deploy_template` and passes it to `proxmox_vm` as `proxmox_vm_template`; the CPU type falls back to the template's `cpu_type` (the site's unless the template sets one); cores and memory still come with the clone. `proxmox_vm`'s cloud-init message names `--template`. Tested with the role's own expressions in a play (`tests/test_host_deploy_template.py`). **Live (2026-12-21):** the throwaway copy of `networks/examples/test.yaml` (VMs 901–903; `test-web` with `template: nixos-2605`, the others on the default), from a scratch folder without `agent-developer.yaml`: all three cloned from VM 110 and deployed (`failed=0`), CPU `x86-64-v2-AES`, 2 cores, 4096 MB, as before. Kept for F7–F9's live tests |
| F6.6 | Done | `networks/README.md`: `template` on `network:` and hosts, `skip_release_check`, a new "Templates" section (resolution, new vs existing VMs, the release rules), the scratch IDs under `vm_id`, the template's `cores`/`memory_mb`/`cpu_type` as defaults, and the new checks under "What validation checks". The host-types skill's field table gains `template` and the scratch IDs. The editor's form fields come with F15 |
| F6.4 | Done | `network_config_proxmox_errors` takes site/templates.yaml's data (`nixlab_templates`; a lone VM ID still means "this template must exist") and runs `template_proxmox_errors`: a template that a host not yet created resolves to must exist, be a Proxmox template and have a cloud-init drive (a template only existing hosts use may be missing); a host's file can't ask for an older release than its VM runs; a move may skip at most one release unless the host sets `skip_release_check: true` (a new host key, a boolean). What a VM runs comes from its notes' `nixpkgs: template=… release=… rev=…` line (`recorded_nixpkgs`, `rev=channel:…` for an adopted host), which F8.4 will write; until then the release rules find nothing to compare. A real `validate-network` (with Proxmox) passes; full suite passes (1262) |
| F6.3 | Done | The checker warns about a declared template no host resolves to (`site/templates.yaml: template X has no hosts`). `template_changes(old, new, old_templates, new_templates)` and `template_change_warnings` in `network_config.py` (also filters) list the hosts a change moves: one message for a new default ("changes the template of N hosts (...). Each needs a move"; hosts with their own or their network's `template:` aren't counted), one per host whose file changed it; new and removed hosts aren't changes. The editor's check (`/api/validate`) already shows the per-host warning before a save; the default-change message is for the site-settings review (F15). Full suite passes (1252) |
| F6.2 | Done | The scratch IDs are settings, `template_build_vm_id: 998` and `template_check_vm_id: 999` in `proxmox/defaults.yaml` (schema: advanced). The loader now runs `nixos_templates.template_errors` and the new `scratch_errors` on the site files: templates can't share an ID or a VM name, or sit on a scratch ID, and the two scratch IDs differ. The network checker refuses a host on a scratch ID (`nixlab_scratch_vm_ids`, passed by the role and the UI) or named like a template's VM; a host on a template's ID was already refused. Full suite (1244) and a real `validate-network` pass |
| F6.1 | Done | `template` is a key on `network:` and on hosts (`NETWORK_KEYS`, `HOST_KEYS`). The checker takes site/templates.yaml's data (`nixlab_templates`, a new fact in `tasks/settings.yml`; the UI passes the loaded templates) and refuses a name that isn't declared, listing the declared ones; given only VM IDs (older callers, tests) it checks the name's form. The inventory gives each vm `template`: its own, else its network's, else `None` for the site's default, which `nixlab_template` resolves. Tests: `tests/test_network_templates.py`, and the editor's check in `test_ui_server`. Full suite passes (1239) |
| F5.6 | Done | **UI machine (2026-12-21):** `site/proxmox.yaml` and `site/templates.yaml` written with `site-settings-init` (its code's `vars.yaml` was identical to this checkout's), committed in its network repository (`f30e95a`), pushed to gitea, and released as `2026-12-21.1 site_settings`, selected: the same network files as the previous release (`2026-12-18.7`, which was at HEAD) plus `site/`. Its code is still the old one, which ignores `site/`, until F2.9 installs the new code. **This checkout:** the same files in `networks/site/` (`7ab50d6`). **Code:** `proxmox/vars.yaml` removed; the loader has no fallback (a folder without `site/` is an error naming `install-home-core.sh` and `site-settings-init --from`); it exports only the Proxmox names (`names`: `proxmox_api_host`, `proxmox_node`, `iso_storage`, `isolated_bridge`, `install_disk`...), and `tasks/settings.yml` sets only those besides `nixlab_site`, `nixlab_default_template` and `nixlab_template_ids`. `site-settings-init` takes `--from <old vars.yaml>` for checkouts from before. Tests use fixture site files (`tests/site_fixture.py`) and the old `vars.yaml` as `tests/fixtures/old-vars.yaml`. Full suite, a real `validate-network` and a `ui-host` check-only run pass. **F5 done; phase 2 done** |
| F5.5 | Done | Scope: the `template_*` scalars, the build address (`template_ip`, `network_prefix_length`, `network_gateway`, `network_nameserver`), `vm_cpu_type` and `network_bridge` move to `nixlab_site`, `nixlab_default_template` and `nixlab_template_ids` (set by `tasks/settings.yml`). The Proxmox connection names (`proxmox_api_host`, `proxmox_node`, `iso_storage`, `isolated_bridge`, `install_disk`...) stay, set from the loader: section 3.1 only removes the `template_*` scalars. Areas: the validator (takes every template's ID); the deploy roles (`proxmox_vm_template`, live on a throwaway test network); `ui-host.yaml` (tests and a check-only run); the template build (live: throwaway template `trial` at VM 900, first-boot address check passed); the UI server (`LiveSettings.loaded`, `default_template()`; the Template page shows the default template) and `install/home_core.py`. Full suite passes but for one flaky OpenBao test that timed out on its local fake server and passes on its own |
| F5.4 | Done | `playbooks/tasks/template.yml` resolves `-e template=<name>` (else the default) into `nixlab_tpl`; `create-template.yaml` and `install-nix.yaml` take every template setting from it (`4f286a2`). **Live:** from a scratch network folder with the site files and a throwaway template `trial` at VM 900, `bootstrap.sh --template trial` built the identical ISO (`nixos-installer-7sff6fc9glcw.iso`) and a template whose configuration matches VM 110's in everything but its name and ID. VM 900 destroyed |
| F5.3 | Done | `bootstrap.sh --template <name>` (default: the default template) reads the template with `nixos_templates.py template-env` and passes its pin to `build-iso`, which overrides nixpkgs with `github:NixOS/nixpkgs/<rev>?narHash=<hash>` and `--no-write-lock-file`: Nix itself refuses a hash mismatch (tried). The playbooks get `-e template=<name>`. For `nixos-2605` the ISO's derivation is identical to today's, and `flake.lock` is untouched |
| F5.2 | Done | `scripts/template-pin <branch> [<rev>]` (with `scripts/template_pin.py`): the branch head from `git ls-remote` unless a rev is given, the hash and date from `nix flake prefetch` (native Nix, else the Nix image), checked against the schema. For `cf9d2fb` it reproduces `flake.lock` exactly; the head of `nixos-26.11` today is `278fc09` (2026-12-19). Tests use stubs for git and nix |
| F5.1 | Done | `plugins/filter/nixos_templates.py`: `resolve`/`nixlab_template` (template, then site values, then defaults; `vm_name` defaults to the name; `eol` by rule or override), `release_key`, `release_steps`, `release_eol`, `release_eol_days`, `template_errors` (default declared, IDs and names unique and clear of hosts, branch matches release). The loader now returns `templates` too, and while `vars.yaml` is the site layer it gives the block `site-settings-init` would write (code shared), so VM 110 resolves as `nixos-2605` today |
| F4.5 | Done | `installer/configuration.nix` reads `NIXOS_INSTALLER_ADDRESS`, `_PREFIX_LENGTH`, `_GATEWAY` and `_NAMESERVER` (an assertion names any that are empty). `python3 plugins/filter/nixlab_settings.py installer-env` prints them from the merged settings; `bootstrap.sh`, `check-flake.sh` and `start_container.sh` set them and pass them into the container, and `build-iso` requires them. Nix evaluates the installer to exactly today's 192.168.1.10/24, gateway and DNS 192.168.1.1. **F4 done** |
| F4.4 | Done | `install/home_core.py` asks three more questions (the Proxmox API host, its node, a free home address for template builds; defaults from the code's settings) and writes `site/proxmox.yaml` and `site/templates.yaml` into the network repository it makes, with `site-settings-init`'s functions. Its Proxmox reads and template stage use those settings. `ui-host-install.yml` now copies and commits `site/` (as it did `app-settings/`) when `networks_from` is a folder |
| F4.3 | Done | `scripts/site-settings-init [<folder>]` (with `scripts/site_settings_init.py`): writes `site/proxmox.yaml` (for this site: `api_host`, `node`, `template_build.address` and `gateway`, nothing else differs from the defaults) and `site/templates.yaml` (`nixos-2605`, VM 110, `nixos-template`, pinned from `flake.lock`). Never commits, never overwrites a file that differs, and the files give exactly today's values (tested). Not yet run on the real network repository: that's F5.6 |
| F4.2 | Done | `validate-network` stops on site file problems (through `tasks/settings.yml`). The loader now works from the files' texts (`load_texts`) and checks `site/templates.yaml` against its schema. Making or selecting a release checks the commit's own `site/` files (`Releases.committed_site_texts`), not the folder's. Release worktrees carry `site/` as git does. The UI's settings are live (`LiveSettings`): the Proxmox and Template pages follow the selected release, and the editor follows the branch's saved files |
| F4.1 | Done | `site` and `app-settings` can't be network names (`FOLDER_NAMES` in `network_config.py`). The playbooks and the UI already list only top-level `*.yaml` files, so `site/` is never read as network files; tests pin both |
| F3.5 | Done | No role default repeats a `vars.yaml` value (`proxmox_vm` takes everything as parameters; `router` only had a comment). Comments that said "Needs proxmox/vars.yaml loaded" now name `playbooks/tasks/settings.yml`, and the validator's messages about the template build address and the CPU type name the site setting as well as the old one. **F3 done** |
| F3.4 | Done | The UI server reads settings through `nixlab_settings` (`ui/server/networks.py` `settings()`): the Proxmox and Template pages from the selected release's folder (else the branch), the editor from the branch, and a problem in the settings shows in the editor's checks. The defaults and schema come with the loader's own checkout when a root has none (tests' scratch roots). Same values as `vars.yaml` while there are no site files (tested); full suite passes (1180) |
| F3.3 | Done | `playbooks/tasks/settings.yml`: loads the settings once per run (later plays reuse the first play's), from the same folder as the network files, and sets the old names in one `set_fact`. The loader now requires `site/templates.yaml` alongside `site/proxmox.yaml`. No task or play `vars:` overrides an old name, so facts outranking them changes nothing. Group 1 (the network playbooks) done: syntax checks, a real `validate-network`, and the full suite (1178 tests) pass. Group 2 (OpenBao and postgres playbooks) done: syntax checks and their tests. Group 3 (`ui-host.yaml`) done: its tests, `test_install_home_core`, and a real `-e ui_host_check_only=true` run. Group 4 (`proxmox/scripts/`) done: syntax checks; a real build waits for phase 4 |
| F2.9 | Done | **2026-12-21:** a check-only run, then the `ui-host.yaml` run (the user's), which also installed this branch's code. `/var/lib/nixlab` is on the data disk (`/dev/sdb`, serial `nixlab-data`); the UI was down 11:24:11–11:24:59. Checked afterwards against `.pre-data-disk`: the network repository has the same HEAD (`f30e95a`), the same refs and no changes, 0/0 against gitea; the selected release is still `2026-12-21.1 site_settings` (its `site/` is read by the new code); the 31 run records are identical; the UI answers on 192.168.1.2:443 with no errors in its log. Found on the way, from before: tag `2026-12-18.5` exists on the UI machine but not on gitea. The old copy stays until `-e ui_host_remove_old_state=true`. **F2 done; phase 1 done** |

### Phase 0 results (2026-12-20)

**Inventory (F1.1).** Every NixOS VM that exists runs the same thing:

| Host | VM | NixOS | Revision | Channel (`.git-revision`) | Channel URL | stateVersion | Generation |
|---|---|---|---|---|---|---|---|
| UI machine (`nixlab`) | 101 | 26.05.20260918.cf9d2fb | `cf9d2fb` | `cf9d2fb` | https://channels.nixos.org/nixos-26.05 | 26.05 | system-9-link |
| home.gitea | 102 | 26.05.20260918.cf9d2fb | `cf9d2fb` | `cf9d2fb` | https://channels.nixos.org/nixos-26.05 | 26.05 | system-12-link |
| home.ws | 109 | 26.05.20260918.cf9d2fb | `cf9d2fb` | `cf9d2fb` | https://channels.nixos.org/nixos-26.05 | 26.05 | system-13-link |
| home.nats | 118 | 26.05.20260918.cf9d2fb | `cf9d2fb` | `cf9d2fb` | https://channels.nixos.org/nixos-26.05 | 26.05 | system-10-link |
| home.openbao | 120 | 26.05.20260918.cf9d2fb | `cf9d2fb` | `cf9d2fb` | https://channels.nixos.org/nixos-26.05 | 26.05 | system-8-link |

- Every host is on `cf9d2fb`, with `stateVersion` 26.05. None was updated by hand, and none needs its `state-version.nix` written by hand (3.4).
- The channel's version suffix is `.20260918.cf9d2fb`, the format 3.4 expected from the flake-built ISO. The pinned build must reproduce it from `nixpkgs.json`'s `date` and `rev`.
- Every root channel is **subscribed to `https://channels.nixos.org/nixos-26.05`**. So a `nix-channel --update` or `nixos-rebuild --upgrade` by hand would move that host on its own today, as section 1 feared. Pinning (F9, F16) ends that.
- No host has `nixpkgs.json` or `state-version.nix` yet.
- `lab` and `workstation-lab` have no VMs in Proxmox today, so phase 3's and phase 5's live tests use throwaway copies, as planned. When they're redeployed, they're cloned from VM 110 and start the same way.

**Token permissions (F1.2).** `GET /access/permissions` gives `VM.Snapshot` and `VM.Snapshot.Rollback` (with `VM.Allocate`, `VM.Config.Disk` and `VM.Config.Options`) on `/`, `/vms` and `/storage`.

**The pin (F1.3)**, on throwaway VM 900, a linked clone of 110:

- `builtins.fetchTarball` accepts the SRI `narHash` from `flake.lock` as `sha256`. The source is `/nix/store/6a2dazby5306q5aaf6f0vvrfngnqklvw-source`. It was **copied from `cache.nixos.org`**, not downloaded from GitHub: the binary cache has this fixed-output path. With a wrong hash, Nix downloaded the archive from GitHub and refused it ("hash mismatch"), so the check works.
- Store paths of the system, built four ways:

  | Built from | Extra options | System |
  |---|---|---|
  | The channel | none | `jgj5akph…-26.05.20260918.cf9d2fb`, the running system |
  | The pin | none | `n7kkzynv…-26.05pre-git`: a GitHub archive has no revision, as expected |
  | The pin | `system.nixos.revision` and `versionSuffix` | `56pdk3if…-26.05.20260918.cf9d2fb`: differs |
  | The channel and the pin | revision, suffix and `documentation.nixos.enable = false` | `fxhg4wmv…` for **both** |

  So the channel and the pin are the same source. The only difference is the NixOS manual (`nixos-manual-html`, `nixos-help`), which embeds the nixpkgs path in its option links. `system-path`, `etc` and the unit files differ only through it. No package differs. **Pinning a host always makes one new generation**, through the manual as well as through the pinning options, which is why it is a `nixos_update` run (section 5).
- The prototype of `common.nix`'s pinning (a module reading `nixpkgs.json`: `nix.nixPath`, `nix.channel.enable = false`, the revision, and the suffix `.<date without dashes>.<rev[0:7]>`) built and switched. Afterwards:
  - `nixos-version` reports `26.05.20260918.cf9d2fb` with the full revision, as before;
  - `NIX_PATH` is `nixpkgs=/nix/store/6a2d…-source:nixos-config=/etc/nixos/configuration.nix`, and `nix-channel` is gone;
  - a plain `nixos-rebuild build`, with no `-I`, gives exactly the running system;
  - the source is in the system's closure (through `NIX_PATH` in `set-environment`), so the system keeps it from garbage collection;
  - `(import <nixpkgs> {}).lib.version` reports `26.05pre-git`, because `lib` reads `.version-suffix` from the source. Versions are read with `nixos-version`, never `lib.version`.
- `date` in `nixpkgs.json` is the **UTC** date of the commit (`lastModified` in `flake.lock`): `cf9d2fb` is 2026-09-18 16:36 UTC, and the channel's suffix is `.20260918`.

**Snapshots (F1.5)**, on VM 900 with a 1 GB data disk (`serial=nixlab-data`), running, with a disk-only snapshot (`vmstate=0`):

- Rolling back brought back both disks' contents (a marker file written after the snapshot was gone) and the **tags**, but **not the notes**: the description kept the text written after the snapshot. So a snapshot rollback must always rewrite the notes' `nixpkgs:` line (4.3, step 7).
- Growing the data disk while a snapshot exists works on LVM-thin (1 → 2 GB, seen by the guest). Rolling back afterwards puts the disk back to its size at the snapshot (1 GB), and the next deploy grows it again.
- `rollback` with `start=1` starts the VM again afterwards.

**Reaching the source from isolated networks (F1.4)**, on a throwaway copy of `networks/examples/test.yaml`: router VM 901 at 192.168.1.90, `test-web` (VM 902, 10.9.0.11, LAN) and `test-proxy` (VM 903, 10.9.1.10, DMZ). The deploy and its checks passed. From both hosts, `github.com` and `cache.nixos.org` answer, and `fetchTarball` of `cf9d2fb` with substitution turned off (`--option substitute false`) downloaded from GitHub and gave the same store path, in 49 s (LAN) and 52 s (DMZ). So F9.4's fallback is optional. The network was destroyed afterwards.

**Template notes (F1.6).** Template VM 900 (VM 900 converted) took new tags and notes through `PUT /config`, and they read back. So section 5's adoption of VM 110 can write its tags and notes without rebuilding it. Phase 2 (site settings) is useful without templates, and can ship as its own pull request.

### F2 live test (2026-12-20)

On a throwaway UI machine, VM 904 (`nixlab-ci`, 192.168.1.91), with scratch copies of the settings and of `home.yaml` (192.168.1.91 reserved, no network PKI, so nothing was asked of the real OpenBao):

1. **Set up with the code from before the data disk** (`d8c464b`, a worktree), so it started as VM 101 is today: state on the root disk, no data disk. Then used: a commit in its network repository, a release made and selected, and a run record. 757 MB of state.
2. **Move with a forced failure** (`-e ui_host_move_test_fail=true`): the disk was added and formatted, the state copied and mounted, the UI answered, then the check failed on purpose. The rollback unmounted, put the old directory back and returned to generation 3 (the move had made 4). The state was back on the root disk with the UI answering and the release selected. This run found a bug: as root, `git` refused the `nixlab`-owned network repository, so the repository checks compared two empty values (fixed in `23ae837`).
3. **Run again: stopped**, as it should, because the data disk had the failed copy. It listed what was there.
4. **The disk emptied by hand, then the real move**: every check passed (selected release, run count, repository status, HEAD). A **reboot** afterwards mounted the disk at boot and started the UI after it.
5. **Run again**: "on the data disk", nothing to move.
6. **`-e ui_host_remove_old_state=true`**: removed `/var/lib/nixlab.pre-data-disk` (757 MB).
7. **VM 904 destroyed and set up again from nothing** with the current code: its state went onto the data disk before anything was installed, with no old copy left. On this boot the data disk was `sda` and the root `sdb`; the playbook finds the disk by serial, so it didn't matter.

VM 904, its volumes, the worktree and its host keys were removed afterwards. Nothing ran against `agent-developer` or VMs 301–310.

## 1. What a template is

A template has two sides. Today both are implicit.

| Side | What it decides | When it matters |
|---|---|---|
| **The Proxmox image** (a VM converted to a template) | Disk layout and size, firmware, the cloud-init drive, default cores and memory, and the NixOS installed in it, including `hardware-configuration.nix` and the channel | Only when a host is **cloned**. A linked clone on LVM-thin doesn't depend on its template afterwards ([TEMPLATE-IP.md](../TEMPLATE-IP.md#phase-0-results-2026-12-18)). |
| **The NixOS release** (a nixpkgs revision) | What every `nixos-rebuild` on the VM builds against: package versions, NixOS options, service module behaviour | On **every deploy**, for the host's whole life |

The second side is why this plan matters for existing hosts. A VM's configuration is built on the VM from `/etc/nixos` against its own root channel ([nixos-module skill](../../../.claude/skills/nixos-module/SKILL.md)). Nothing in the deploy sets or updates that channel. So:

- a host runs whatever channel its template was installed with, at whatever revision the ISO had when the template was built;
- every host runs the same revision today only because `flake.lock` hasn't changed since the first commit (`1d172ed`). It pins nixpkgs `cf9d2fb`, so every ISO, and every build of VM 110, had the same nixpkgs. The first `nix flake update` followed by a template rebuild would split the hosts, and nothing would record which host has which revision;
- the installed channel most likely still points at `nixos-26.05` on nixos.org, so `nix-channel --update` or `nixos-rebuild --upgrade` run by hand on a VM would move that VM on its own;
- there is no way to upgrade a host short of `nix-channel` by hand.

Under this plan, **a host's template names the release and revision it should run**, and the deploy makes the VM match, but only through an explicit move (section 4).

**`system.stateVersion` is not part of a template.** It is the release a machine was *first installed* with, and it must never change afterwards ([common.nix](../../../modules/common.nix); it decides data formats such as the PostgreSQL major version). Today it is hard-coded as `"26.05"` in `common.nix` for every VM. That is correct only while every VM started on 26.05. A host made from a 26.11 template must get `"26.11"`. A 26.05 host moved to the 26.11 template must keep `"26.05"`. Section 3.4 moves it out of `common.nix`.

## 2. What exists

| Area | Today | Gap |
|---|---|---|
| Template settings ([proxmox/vars.yaml](../../../proxmox/vars.yaml)) | Scalars `template_vm_id`, `template_vm_name`, `template_cores`, `template_memory_mb`, `template_disk_size_gb`, `template_disk_storage`, `template_cloudinit_storage` | One template only |
| Site settings ([proxmox/vars.yaml](../../../proxmox/vars.yaml)) | In the **code** repository, read by every playbook (`vars_files`) and the UI server: real defaults (cores, memory, disk size, CPU type) mixed with facts about this site (`proxmox.home.lan`, node `com`, `local-lvm`, `vmbr0`, `192.168.1.10`, gateway and DNS `192.168.1.1`, template VM 110) | The UI can't edit them, releases don't pin them, and a code update can conflict with a local edit. Nothing marks which values are defaults and which are site facts. |
| Installer ([installer/configuration.nix](../../../installer/configuration.nix)) | Hard-codes `192.168.1.10/24`, gateway and DNS `192.168.1.1` | Duplicates `template_ip` and friends; a change to `vars.yaml` doesn't reach it |
| nixpkgs ([flake.nix](../../../flake.nix), `flake.lock`) | One input, `nixos-26.05`, used only for the installer ISO | One release; VMs don't use the pin at all; a pin in the code repository can't be changed from the UI |
| Template build ([bootstrap.sh](../../../bootstrap.sh), [create-template.yaml](../../../proxmox/scripts/create-template.yaml), [install-nix.yaml](../../../proxmox/scripts/install-nix.yaml)) | Builds `nixosConfigurations.installer` and makes VM `template_vm_id` | No way to say which template to build |
| Cloning ([proxmox_vm](../../../roles/proxmox_vm/tasks/main.yml)) | Clones `template_vm_id`, checks it has a cloud-init drive | No per-host source |
| `stateVersion` ([common.nix](../../../modules/common.nix)) | `"26.05"` for every VM, rewritten on every deploy | Wrong for any host first installed on another release |
| The VM's nixpkgs | The root channel from the ISO, never touched by a deploy | Not pinned, not recorded, not upgradeable |
| Validation ([network_config.py](../../../plugins/filter/network_config.py)) | `vm_id` may not be the template's; the template must exist in Proxmox (`network_config_proxmox_errors`) | One template ID |
| Tags ([network_config.py](../../../plugins/filter/network_config.py) `proxmox_tags_*`) | `nixlab`, `net-<network>`, `type-<type>` | Nothing says which template or release a VM is on |
| UI template page ([template.py](../../../ui/server/template.py), [Template.tsx](../../../ui/web/src/Template.tsx)) | VM 110's state, its possible linked clones, ISOs, the `template-build` run | One template |
| Run locks ([nixlab_lock.py](../../../plugins/callback/nixlab_lock.py)) | `template.lock`: a build excludes every network run | Fine for now (decision 6) |
| UI machine ([ui-host/settings.yaml](../../../ui-host/settings.yaml), [ui-host.yaml](../../../playbooks/ui-host.yaml)) | A full clone of VM 110 with only its root disk, the template's 20 GB. Everything it keeps is in `/var/lib/nixlab` on that disk: the code checkout (with `build/`), the network repository and release checkouts, run history, accounts, locks and the bootstrap set | ISO builds would fill the same disk as the UI's state and system. The machine can't be moved to another template or replaced without moving that state by hand (section 3.12). |
| Others that read `vars.yaml` or the `template_*` scalars | [install/home_core.py](../../../install/home_core.py) `stage_template`, [ui-host.yaml](../../../playbooks/ui-host.yaml), [ui_host.py](../../../plugins/filter/ui_host.py), [networks.py](../../../ui/server/networks.py), [app.py](../../../ui/server/app.py), [proxmox.py](../../../ui/server/proxmox.py); the roles `network_config` (`main.yml`, `proxmox.yml`), `host_deploy`, `proxmox_vm` (tasks and defaults), `proxmox_vm_remove`, `isolated_bridge`, `router` (defaults) and `nixos_base` (`placement.yml`, `switch.yml`); every playbook in `playbooks/`; `upload-iso.yaml`, `isolated-bridge.yaml`, `create-template.yaml` and `install-nix.yaml` in `proxmox/scripts/` | Each needs the merged settings, the default template, or a set of template IDs. The list comes from a grep, and phase 2 is done only when the same grep finds nothing. |
| App settings catalogues (`roles/<type>/app-settings-keys.json`) | Made from the version `flake.lock` pins | Per release once there are several (section 3.9) |

## 3. Design

### 3.1 Defaults in the code, site settings and templates with the network files

**A site** is one installation of this project: the Proxmox it deploys to, and everything specific to that environment rather than shared by everyone who uses the code. Here that is:

- **the Proxmox:** `proxmox.home.lan`, node `com`, its storages (`local-lvm` here, which is also the default, so the site file doesn't repeat it), the `vmbr0` home bridge;
- **the home LAN it sits on:** `192.168.1.0/24`, gateway and DNS `192.168.1.1`, and the address template builds use (`192.168.1.10`);
- **its templates and their pins;**
- **its networks and hosts:** `home`, `lab`, `workstation-lab`, `agent-developer`;
- **the network repository and UI machine** that manage them.

The **code** is the same at every site. A **network** is one segment within a site, so settings that apply to every network belong to the site, not to `networks/home.yaml`. A **new site** has nothing built yet: no template and no hosts, as during a fresh `install-home-core.sh`. A site has **one Proxmox node**. A cluster, with `node` per template or per host, is outside this plan.

Every setting comes from one of three layers. A later layer overrides an earlier one, key by key:

| Layer | Where | Holds | Edited by |
|---|---|---|---|
| **Defaults** | Code repository: `proxmox/defaults.yaml`, which replaces `vars.yaml` | Only values that make sense on any Proxmox: `cores: 2`, `memory_mb: 4096`, `disk_size_gb: 20`, `cpu_type: x86-64-v2-AES`, `storage: local-lvm`, `install_disk: /dev/sda`, `api_user: ansible@pve`, `api_token_id: automation`, `full_clone: false` | Code changes |
| **Site** | Network repository: `site/proxmox.yaml` and `site/templates.yaml`, next to `app-settings/` | Facts about this site: the Proxmox API host and node, its storages and home bridge, the address a template build uses, the templates and their pins, and overrides of any default | The UI (admin), or a text editor; checked, committed and released like a network file |
| **Network and host** | `networks/<name>.yaml` | `template:`, `cpu:`, `cores:`, `memory_mb:`, `full_clone:`, as today | The UI (operator) |

Secrets stay where they are (`proxmox/.env`: `PROXMOX_TOKEN_SECRET`, the key paths).

Where each key of today's `vars.yaml` goes:

| Today | Becomes | Layer |
|---|---|---|
| `proxmox_api_host`, `proxmox_node` | `api_host`, `node` | Site, required |
| `proxmox_api_user`, `proxmox_api_token_id` | `api_user`, `api_token_id` | Default (`ansible@pve`, `automation`) |
| `proxmox_validate_certs` | `validate_certs` | Default `false`; a site with a trusted Proxmox certificate sets `true` |
| `iso_storage` | `iso_storage` | Default `local` |
| `template_vm_id`, `template_vm_name` | the template's `vm_id`, `vm_name` | Site, in `site/templates.yaml` |
| `template_memory_mb`, `template_cores`, `vm_cpu_type` | `memory_mb`, `cores`, `cpu_type` | Default, overridable per site and per template |
| `template_disk_size_gb`, `template_disk_storage`, `template_cloudinit_storage` | `disk_size_gb`, `disk_storage`, `cloudinit_storage` | Default (`20`, `local-lvm`, `local-lvm`), overridable per site and per template |
| `network_bridge` | `home_bridge` | Default `vmbr0` |
| `isolated_bridge` | `isolated_bridge` | Default `vmbr1` |
| `template_ip`, `network_prefix_length`, `network_gateway`, `network_nameserver` | `template_build: {address, prefix_length, gateway, nameserver}` | Site, required, except `prefix_length` (default `24`) and `nameserver` (defaults to `gateway`) |
| `install_disk` | `install_disk` | Default `/dev/sda` |

The defaults table above lists the main ones. `proxmox/defaults.yaml` holds all of them.

- **A value with no sensible default has none.** `api_host`, `node`, the template build address and its gateway are required in `site/proxmox.yaml`. A missing one is a validation error naming the key and the file, not a silent `proxmox.home.lan`.
- **Site files are part of a release.** A deploy uses the site settings of the selected release, together with its network files. Template definitions and pins are then versioned with the hosts that use them, and selecting an older release brings back its pins too.
- **Which copy the UI reads.**
  - Everything that acts on or reads Proxmox (the VM list, the Templates page, every run) uses the **selected release's** site settings.
  - The editor and the Site settings page show the **branch's**, as for network files.
  - With no release selected, as on a new site, or on a workstation whose network folder isn't a repository of its own, both read the folder as it is.
- **One loader.** `plugins/filter/nixlab_settings.py` merges the layers and checks them against a schema kept in the code (`proxmox/schema/`, with the same form hints as `networks/schema/`). The playbooks' `vars_files: ../proxmox/vars.yaml` becomes one task file, `playbooks/tasks/settings.yml`, that every play includes first. The UI server ([app.py](../../../ui/server/app.py), [networks.py](../../../ui/server/networks.py), [proxmox.py](../../../ui/server/proxmox.py), [template.py](../../../ui/server/template.py)) calls the same module. It reports where each value came from, so the UI can show "default" or "site" next to it.
- **The installer** gets its address, gateway and DNS from the build environment, as it already gets its SSH key (`builtins.getEnv`, `--impure`). `bootstrap.sh` sets them from the merged settings, so the address is in one place.
- **Migration** (phase 2). `scripts/site-settings-init` writes `site/proxmox.yaml` from today's `vars.yaml`, keeping only values that differ from the new defaults, and `site/templates.yaml` with `nixos-2605` (section 5). It writes the files for review and never commits them itself. `install/home_core.py` writes the same files from the settings it already asks for.
- **Files in the network folder.** The checker treats every top-level `*.yaml` there as a network file. `site/` is a folder, like `app-settings/`, so it isn't one. `site` can't be a network name.

#### `site/templates.yaml`

```yaml
default: nixos-2605

templates:
  nixos-2605:
    release: "26.05"           # NixOS release; also the stateVersion of hosts first made from it
    nixpkgs:                   # the pin: what the template's ISO and its hosts build against
      branch: nixos-26.05
      rev: cf9d2fb3e50fa1cd5114c47505ea9177f7ff5f49
      narHash: sha256-…
      date: 2026-09-18         # the commit's UTC date: the version suffix and the age shown in the UI
    vm_id: 110
    vm_name: nixos-template    # kept, so VM 110 isn't renamed
  nixos-2611:
    release: "26.11"
    nixpkgs: { branch: nixos-26.11, rev: …, narHash: …, date: … }
    vm_id: 9011
    # Optional; each overrides the site value, which overrides the default:
    # cores, memory_mb, disk_size_gb, disk_storage, cloudinit_storage, cpu_type, eol
```

- **Names** are `[a-z0-9-]`, because they also appear in Proxmox tags and as VM names. Proxmox VM names may not contain dots, so it's `nixos-2611`, not `nixos-26.11`. `vm_name` defaults to the name.
- **`vm_id`**: templates get their own range, `9000–9099`, away from hosts (109–120, 213–223, 301–310) and the throwaway test VMs (900–904). The range is a default (`template_vm_ids` in `defaults.yaml`), and the site can change it. 110 keeps its ID. The validator refuses a host on any template's ID.
- **Settings that differ per template** are the build and first-clone defaults: `cores`, `memory_mb`, `disk_size_gb`, `disk_storage`, `cloudinit_storage` and `cpu_type`. A host's own `cores`, `memory_mb` and `cpu` still win, as today.
- **`eol`** is the date the release stops getting security fixes. It defaults by rule: a `YY.05` release ends on 31 December of that year, and a `YY.11` release on 30 June of the next. It is only set to override that.
- **`template_vm_id`, `template_vm_name` and the other `template_*` scalars go away.** A filter `nixlab_template(name)` resolves a template with every layer merged in, and playbooks and the UI call it.

`plugins/filter/nixos_templates.py` holds the resolution, the checks, the EOL rule and the release comparisons, so the playbooks, the validator and the UI share one copy.

### 3.2 The pin is in the template, not in `flake.lock`

A template defined from the UI can't add a flake input, so the pin lives in `site/templates.yaml` (above) and is used three ways:

- **The ISO.** `flake.nix` keeps one `nixpkgs` input. `bootstrap.sh --template <name>` builds `.#installer` with `--override-input nixpkgs github:NixOS/nixpkgs/<rev> --no-write-lock-file`, so the code checkout's `flake.lock` is never rewritten. It then checks that the source it fetched has the template's `narHash`. A mismatch stops the build.
- **The hosts** build against the same `rev` and `narHash` (section 3.4).
- **The code's own `flake.lock`** stays as the release the code is developed and tested against: the evaluation check's baseline (3.9) and the source of the app settings catalogues. It no longer decides what any VM runs.

**Making a pin** needs the `narHash`, which needs Nix: `nix flake prefetch --json github:NixOS/nixpkgs/<rev>`. The UI machine has Nix (`NIXLAB_NATIVE_NIX=1`). A workstation uses the project's Nix image, as `bootstrap.sh` does. `scripts/template-pin <branch> [<rev>]` prints the `nixpkgs:` block, using the branch head when no rev is given. The UI calls the same script (3.8, 3.10).

`bootstrap.sh --template <name>` (default: the default template) builds and uploads that template's ISO, whose name already carries the build hash. It runs the template playbooks with `-e template=<name>`, which resolve `vm_id`, `vm_name` and the build settings through `nixlab_template`. `--force` still means "destroy and rebuild *this* template's VM".

### 3.3 Network files: `template:` on a network and on a host

| Where | Key | Meaning |
|---|---|---|
| `network:` | `template` | Default for this network's hosts. Optional. |
| a host | `template` | This host's template. Optional. |

Resolution: **host → network → `site/templates.yaml`'s `default`**. The validator resolves each host's template once (`vm.template`, with its release) and checks that it names a declared template.

What `template:` means depends on whether the VM exists:

- **No VM yet:** the deploy clones this template. Its Proxmox VM must exist and have a cloud-init drive (`network_config_proxmox_errors`, and the existing assert in `proxmox_vm`, now per template).
- **VM exists:** `template:` is the release the host *should* run. If the VM runs another one, a plain deploy **stops for that host before changing anything** and names the move command (decision 2). It never reclones, and never upgrades as a side effect.

Removing `template:` from a host or network falls back to the default. Changing the default would therefore ask for a move on every host that didn't set its own. The validator warns about this ("changes the template of 12 hosts"), and the UI shows it in the review before saving.

### 3.4 What the VM runs: the nixpkgs pin, the record, and `stateVersion`

**The pin** (decision 1). Every `nixos-rebuild` the deploy runs uses the template's pinned nixpkgs, fetched once and checked against its hash. The VM's own configuration points `nix.nixPath` at the same copy, so a manual `nixos-rebuild` on the VM agrees with the deploy:

- **The record on the VM.** `nixos_base` writes `/etc/nixos/nixpkgs.json`: `{template, release, rev, narHash, date}` from the template's pin.
- **Fetched once, checked.** Before building, the deploy fetches the source on the VM with `builtins.fetchTarball { url = "https://github.com/NixOS/nixpkgs/archive/<rev>.tar.gz"; sha256 = <narHash>; }` (`nix-instantiate --eval --read-write-mode`). That prints a `/nix/store` path only if the hash matches. The deploy adds a garbage-collection root for it (`/nix/var/nix/gcroots/nixlab-nixpkgs`). That root matters only between the fetch and the switch: once a pinned system is running, its closure holds the source (phase 0). `switch.yml` then passes **that store path**, never a URL, as `-I nixpkgs=` to both the build and the switch. A URL given to `-I` would be fetched again, without any hash check, so the build and the switch could see different source.
- **`common.nix` pins only when `nixpkgs.json` exists** (`builtins.pathExists ./nixpkgs.json`). It then:
  - evaluates the same `fetchTarball`, which finds the same store path already there;
  - sets `nix.nixPath = [ "nixpkgs=<that path>" "nixos-config=/etc/nixos/configuration.nix" ]` and `nix.channel.enable = false`;
  - sets **`system.nixos.revision`** and **`system.nixos.versionSuffix`** from the file. The suffix is `.<date without dashes>.<first 7 characters of rev>`, which phase 0 confirmed matches what the hosts report.

  The last step matters because a GitHub archive carries no revision information. Without it, `nixos-version` would report no revision, and its version label would differ from the channel's, so even pinning at the *same* revision would make a new generation. Phase 0 read the format the hosts report: `.20260918.cf9d2fb`.
- **Without `nixpkgs.json`, `common.nix` sets none of this,** and the VM builds against its channel as today. That covers hosts adopted but not yet pinned (section 5), the UI machine until it is pinned (3.13), and the template itself.
- **Where the source comes from.** The source is a fixed-output path, so Nix first asks the binary cache for it. In phase 0, `cf9d2fb`'s source came from `cache.nixos.org`. GitHub (`github.com`, `codeload.github.com`) is needed only for a revision the cache doesn't have. Phase 0 checks that a host on an isolated network, in its LAN and in its DMZ, can fetch the archive. If a VM can't, the deploy falls back to fetching the same `fetchTarball` on the machine running the run (the UI machine's Nix, or the project's Nix image) and copying the store path to the VM (`nix copy --to ssh-ng://`). The hash check is the same either way, so the store path is too.
- **Hash format.** `flake.lock` stores the `narHash` as `sha256-…` (SRI). Phase 0 confirms that `fetchTarball`'s `sha256` accepts that form on these VMs. If it doesn't, `template-pin` also stores the base-32 form.

Pinning always makes one new generation. The pinned configuration sets `nix.nixPath` and `nix.channel.enable`, which change `/etc/nix` and the environment, and the NixOS manual embeds the nixpkgs path (phase 0). That is expected: pinning an adopted host is a `nixos_update` run, with its snapshot (section 5). What phase 0 checks is that the *source* is the same. It builds a throwaway clone's system at `cf9d2fb` from the channel and from the fetched pin, with the revision and suffix set and the NixOS manual turned off, and compares the two store paths. **Done (2026-12-20): they are the same** (see Phase 0 results).

**The record.** After every successful switch, the deploy records what the VM now runs in three places:

- `/etc/nixos/nixpkgs.json` on the VM;
- a Proxmox tag `tpl-<template>`, a new project tag kind next to `net-` and `type-`, replaced like them by `proxmox_tags_merge`;
- a line in the VM's Proxmox notes, `nixpkgs: template=<name> release=<release> rev=<rev>`. `switch.yml` writes it next to the address it already records there, keeping the notes' other lines. For an adopted host that isn't pinned yet, the line reads `rev=channel:<rev>`, with the channel's revision.

The UI can then show each template's hosts, and which revision each one runs, without logging in to any of them. The tag and the notes say what the VM *runs*, not what the file asks for. The two differ only while a move is pending.

**`stateVersion`.** It moves from `common.nix` to `/etc/nixos/state-version.nix`, which is **written once and never overwritten**, like `hardware-configuration.nix`:

- `install-nix.yaml` writes it into the template as the template's `release`, so every clone starts with the right value;
- `nixos_base` writes it only if it is missing (`force: false`), with `"26.05"`. Only a VM built before this plan can lack the file, and every such build was 26.05. If `nixos-version` on a VM without the file isn't 26.05, the deploy stops for that host rather than guess. Phase 0 checks that every existing host really reports 26.05 (`nixos-option system.stateVersion`). Any that don't get their real value written by hand before phase 3 ships;
- `common.nix` imports `./state-version.nix` and no longer sets `system.stateVersion`;
- `verify` reads it back and fails if a host's `stateVersion` is newer than its release, which can only mean someone edited it.

### 3.5 A new host

`host_deploy` passes `vm.template` to `proxmox_vm`. The role clones `template.vm_id`, checks that template's cloud-init drive and applies its `cores`, `memory_mb` and `cpu_type` defaults. The first deploy then writes `nixpkgs.json` for that template. The clone already runs that release, so the first switch is not an upgrade, unless the template was built before its pin was last updated. In that case it is a revision update within one release, and the deploy says so ("built from 26.11.20261201, switching to 26.11.20261215"). That is allowed on a new host, because there is nothing on it to lose.

`ui-host.yaml` and `install/home_core.py` use the default template.

### 3.6 An existing host

The deploy reads `/etc/nixos/nixpkgs.json` (in `identity.yml`, after the MAC check, before anything is written). It compares the **release and revision**, not the template's name, with the pin of the host's template:

| The VM runs | Plain deploy |
|---|---|
| The same release and revision | As today. If the template's *name* differs (two templates on the same pin, differing only in build settings, 4.5), only the tag and the notes are updated. |
| The same release, an older revision | Stops for the host: "run with `-e nixos_update=true`" (decision 3) |
| The same release, a newer revision than the pin | Stops for the host: "the VM is newer than its template's pin; update the pin, or choose another template". A revision is never moved backwards. |
| Another release | Stops for the host: "this is a template move; run `move-template.yaml`" (section 4) |
| No `nixpkgs.json`, and `nixos-version` is the template's release | Adopted (section 5) |
| No `nixpkgs.json`, another release | Stops for the host: "adopt this host first" |

"Stops for the host" fails that host and leaves it unchanged. In `deploy-network`, the other hosts carry on, as they do after any one host fails.

### 3.7 Validation

- `template` (network and host) names a declared template. A typo lists the declared ones.
- No host `vm_id` equals any template's `vm_id`. Two templates may not share a `vm_id` or `vm_name`.
- **With Proxmox** (`network_config_proxmox_errors`, which reads each VM's tags and notes, 3.4). These need to know what each VM runs, so they aren't part of the file-only checks:
  - **Releases may only go forward.** A host whose file asks for an older release than its VM's notes say it runs is an error. NixOS downgrades aren't supported once services have migrated their data.
  - **A move may skip at most one release** (26.05 → 26.11, not 26.05 → 27.05) unless `skip_release_check: true` is set on the host (decision 4). NixOS keeps renamed-option aliases for about one release, and services such as gitea only promise migrations from the previous version.
  - Every template used by a host whose VM **doesn't exist yet** must exist in Proxmox, be a template and have a cloud-init drive. A template used only by existing hosts may be missing, which is what makes retiring one possible (section 6).
- Warnings: a template no host uses; a host whose pending move is waiting (file ≠ tag), listed per network.

### 3.8 Web UI

- **Templates page** (was Template): one card per declared template, showing its release, pinned revision, Proxmox VM state, ISO, **hosts on it** (from `tpl-` tags; hosts without a tag are listed as "not adopted") and **hosts asking for it** (from the files). Building and rebuilding take the template name. The existing guard against linked clones stays, per template.
- **Editor:** `template` is a select on the network form and an advanced field on the host form, showing "default (nixos-2605)" when unset. The review before saving lists every host whose template changes, and says that each needs a move.
- **Host panel:** "NixOS 26.05 (nixos-2605)". When the file and the VM disagree: "Move pending: nixos-2605 → nixos-2611", with a **Move to template…** action that starts `move-template` and asks for the host name to be typed, as destroy does.
- New run kind `template-move` (`network`, `host`), under the network lock.
- **New template…** (admin), on the Templates page. A form with:
  - the release, picked from the NixOS release branches GitHub lists (`nixos-YY.MM`, not `-small` or `unstable`), with the ones the code has been tested on marked;
  - the name (suggested: `nixos-YYMM`);
  - the VM ID (suggested: the next free one in the template range);
  - the build settings, showing what each inherits ("2, from defaults").

  Saving pins the branch head (`scripts/template-pin`) and commits `site/templates.yaml` after validation, like a network file. A release that the code hasn't been tested on also runs the evaluation check (3.9) and shows its result before saving. The template is then **declared but not built**. Its card says so and offers **Build**, which runs `bootstrap.sh --template <name>`, then the check. Section 3.11 describes the whole process, its states and its failures.
- **Site settings** (admin): a page for `site/proxmox.yaml`, shown as a form from its schema, with each value marked "default" or "site". Saving is validated and committed like any other edit. Changing the Proxmox API host or node warns that the UI's own view of Proxmox changes with it.
- **ISOs**, on each template's card (3.11, "Building the ISO"): the template's ISOs, each with its pin, size, build date and state (current, stale, uploaded, unknown). The card has three actions:
  - **Build ISO** builds an ISO for the template's current pin, without touching Proxmox;
  - **Upload** copies it to Proxmox;
  - **Build template from this ISO** offers only an ISO whose pin matches the template's.

  Each ISO can also be deleted, and the card has a **Clean up** action. The page shows free space on the UI machine next to them. New run kinds:
  - `iso-build` (`template`);
  - `iso-upload` (`iso`);
  - `template-build` gains an `iso` option.
- **Template edits:** changing a template's build settings applies only to its next build, and the card says "rebuild to apply". A template's `release` can't be changed. A new release is a new template, because hosts and `stateVersion` refer to it.

### 3.9 Release-specific Nix and app settings

The roles' Nix files have to evaluate on every release in use:

- Release differences are written in place, with `lib.versionAtLeast config.system.nixos.release "26.11"` and a comment saying why. If they grow, a release gets its own `modules/release/<release>.nix`, which `common.nix` imports by release. The nixos-module skill documents this pattern and drops "The channel is `nixos-26.05`".
- **An evaluation check** (phase 4): for each template in use and each host type, evaluate a stub host (rendered role files, a stub `hardware-configuration.nix`) with that template's nixpkgs in the Nix Docker image (`nix-instantiate --eval` of `config.system.build.toplevel.drvPath`). It needs Nix, which the unit suite doesn't have, so it is its own check: `scripts/check-eval.sh`, listed on the UI's Tests tab next to `test-flake`. It runs in the project's Nix image, or with the UI machine's own Nix. It also runs when a template is declared and before every move, so "this role doesn't evaluate on 26.11" shows up before any VM changes.
- App settings catalogues become `app-settings-keys.<release>.json`. The checker uses the host's release. Until a release has its own catalogue, it falls back to the newest one with a note.

### 3.10 Keeping templates current

**What the UI shows**, per template, on the Templates page and as a badge in the navigation when any template needs attention:

| Shown | From | Attention when |
|---|---|---|
| Pinned revision and its age | `nixpkgs.date` | — |
| Commits on the branch since the pin, with a link to the compare view | GitHub's public API (`GET /repos/NixOS/nixpkgs/compare/<rev>...<branch>`), read-only and unauthenticated, cached for a day. The count is the response's `ahead_by`: its `commits` list stops at 250 | Behind by any commit for more than 14 days (decision 11) |
| Expected end of life | `eol`, or the rule in 3.1. Shown as "expected", because the real date has varied by a few weeks; `eol:` corrects it | Within 60 days, or past |
| Hosts not on the pin | The `nixpkgs:` line in each VM's notes (3.4) | Any, once the pin has moved |

Nothing here reaches a VM. If GitHub can't be reached, the page says so and shows what it last knew.

**Updating a pin** is a reviewed change:

1. **Update pin…** on the card runs `scripts/template-pin <branch>`, then shows the old and new revisions, their dates and the compare link.
2. Saving commits `site/templates.yaml`. Then release and select, as for any edit. Hosts are unchanged.
3. **Optional:** rebuild the template, so new clones start on the new pin. Without a rebuild, a new clone takes the update on its first deploy (3.5).
4. **Per host:** `nixos_update` (section 4.3), one host at a time, in the order of 4.4, or a whole network in one run (4.4, "A network at a time"). The Templates page lists the hosts still on the old pin.

**A scheduled check**, a daily timer on the UI machine (or a cron entry on a workstation), runs the GitHub comparison for every template. When a pin is behind, it prepares the pin update as a **draft**. It never commits, releases or deploys.

- A draft is a file outside the network repository, `/var/lib/nixlab/pin-drafts/<template>.json`: `{template, from: <current pin>, to: <new nixpkgs block>, compare_url, found}`. On a workstation it is `ui-state/pin-drafts/`.
- The Templates page shows it on the template's card. **Review** opens the **Update pin…** dialog filled in from it, and saving goes through the usual validation and commit. Saving or dismissing removes the draft.
- A newer check replaces the draft. A draft whose `from` no longer matches the template's pin in the branch (someone updated it another way) is dropped.

If the network repository's gitea remote is set up later, opening a pull request there is an alternative (decision 11).

**Approaching end of life:** when a release is within 60 days of its end, its card says which newer template exists. If none exists, it offers **New template…** with the next release filled in. Hosts on a release past its end are listed on the dashboard.

### 3.11 Creating a template

#### States

A template goes through these states. The Templates page shows the state on each card, and the validator and the deploy act on it.

| State | Means | Recorded in |
|---|---|---|
| **Declared** | An entry in `site/templates.yaml`, with a pin. There is no VM yet. | The site file |
| **Built** | Its VM exists and is a Proxmox template, built from a known pin | The template VM's notes and tags (below) |
| **Checked** | A throwaway clone of *this build* booted, ran the pinned release and built a configuration | The template VM's notes |
| **In use** | At least one host resolves to it, or runs it (`tpl-` tag) | The files and tags |
| **Stale build** | Built and checked, but from an older pin than the file now has | Notes vs. the site file |
| **Failed build** | Its VM ID exists but isn't a template: a build stopped partway | Proxmox |

**Only a checked template can be used**: for cloning a new host, as a move's target, or as the default. A host whose VM doesn't exist yet, and whose template isn't checked, is a validation error naming the template and its state (decision 13). A **stale build** can still be used. New clones take the newer pin on their first deploy (3.5), and the card offers a rebuild.

**What a build records on the template VM**, so the state can be read from Proxmox without logging in to anything:

- a tag `nixlab-template`, plus `tpl-<name>`. A VM tagged `nixlab-template` is never treated as a host: it is never pruned, and never counted as a linked clone;
- a line in its notes, `nixlab-template: <name> release=26.11 rev=<rev> built=<date> run=<run id>`;
- after a check, `checked=<date> run=<run id>`. A rebuild removes it, because the check was of the previous build.

`create-template.yaml` adds the tags. `install-nix.yaml` writes the notes, just before converting the VM to a template.

#### Steps

**1. Declare.** This writes the entry, its pin and its settings to `site/templates.yaml` (3.1) and commits it, after validation. The checks:

- the name and VM ID are unique, and the VM ID is in the template range and free in Proxmox;
- the release is a NixOS release branch (`nixos-YY.MM`);
- the pin's `rev` is on that branch, and its `narHash` matches;
- the build settings fit the node (storage exists, disk size, cores, memory);
- **the evaluation check (3.9) passes for every host type** against the pin. A release the code hasn't been tested on is allowed, but the failures are listed. A role that doesn't evaluate blocks *using* the template for that type, not declaring it.

Declaring changes nothing in Proxmox. A declared template can be removed from the file again freely. The validator refuses only while a host resolves to it.

**2. Release and select**, as for any edit. The build runs from the selected release, so it uses the settings and pin that were checked.

**3. Build:** `bootstrap.sh --template <name>`, or **Build** on the card. It runs three stages, which can also be run one at a time (see "Building the ISO" below). The first two stages don't touch any VM. The third runs under the template lock (no network runs at the same time), and in this order:

1. Use the newest current ISO for the pin, or build one, and check the `narHash`.
2. Upload the ISO, unless Proxmox already has it.
3. Create the VM.
4. Install NixOS, writing `state-version.nix` with the template's release (3.4).
5. Boot the installed system at the template build address, and run the checks `install-nix.yaml` already makes: the admin login, `nixos-version`, and the first-boot address unit. One check is new: `nixos-version` must report the pinned revision.
6. Write the notes, including the ISO's name (`iso=<name>`), then convert the VM to a template.

**4. Check:** `check-template.yaml -e template=<name>`, or **Check** on the card. It runs straight after a build, and can also be run on its own. It uses the template lock, a scratch VM ID for checks (`template_check_vm_id`, default 999, which the site can change) and the template build address, which is free while the lock is held.

1. Linked-clone the template to the check ID. Set its cloud-init address to the template build address, on the home bridge.
2. Boot it and log in as admin. Check:
   - `nixos-version` is the pinned release and revision;
   - `/etc/nixos/state-version.nix` is the template's release;
   - nothing in `systemctl --failed`.
3. Write `common.nix`, a stub `network.nix` and `nixpkgs.json` for the pin, as a first deploy would. Fetch the pin and check its hash (3.4), then run `nixos-rebuild build -I nixpkgs=<its store path>`. That proves the VM can fetch the pin, and that the shared modules build on it. Nothing is switched.
4. Destroy the scratch VM and forget its host key. That also happens if any step fails, unless `-e keep=true` was given.
5. On success, add `checked=` to the template's notes.

It never deploys a host type. Those are covered by the evaluation check without a VM, and by the first real host, which should be a low-stakes one (phase 4).

**5. Use it:**

- **New hosts:** set `template:` on a host or network. The first host on a new release should be a throwaway, or a host whose data doesn't matter.
- **Existing hosts:** a move (section 4).
- **As the default:** change `default:` in `site/templates.yaml`, on its own commit. The review lists every host without its own `template:`. Each of them shows a pending move until it is moved or given an explicit `template:` (3.3). The UI offers **Pin current hosts** in the same save. It writes `template: <old default>` on every network that doesn't set one, so changing the default affects new hosts only, until hosts are moved deliberately. *(Since replaced: it now pins each deployed host that takes the default, not the network, so undeployed and new hosts get the new default. See [TEMPLATES-PAGE.md](../TEMPLATES-PAGE.md), 4.1.)*

#### Building the ISO

An ISO can be built, uploaded and used as separate steps, from the UI or a terminal:

| Stage | Terminal | UI run | Touches | Lock |
|---|---|---|---|---|
| Build | `bootstrap.sh --template <name> --iso-only` | `iso-build` | `build/` and the Nix store on the machine it runs on | `iso` |
| Upload | `bootstrap.sh --upload-only build/<iso>` | `iso-upload` | Proxmox ISO storage (`iso_storage`) | `iso` (shared) |
| Template | `bootstrap.sh --template <name> --from-iso build/<iso>` | `template-build` with `iso` | The template VM | `template`, plus `iso` (shared) |

- **Where it runs.** On the UI machine, the build uses its own Nix (`NIXLAB_NATIVE_NIX=1`, as `bootstrap.sh` already does there). On a workstation, it uses the project's Nix image. Either way it uses the template's pin (3.2), the installer's SSH key from the bootstrap set, and the template build address from the site settings.
- **Locks.** A new lock kind, `iso`, in [nixlab_lock.py](../../../plugins/callback/nixlab_lock.py). A build or a clean-up holds it exclusively. An upload or a template build holds it shared, so an ISO in use is never deleted underneath them. Building an ISO doesn't take the template lock, so it can run while networks are being deployed.
- **What a build records.** Each ISO gets a file next to it, `build/<iso>.json`: `{template, release, rev, narHash, code_commit, built, run, size}`. ISOs are named `nixos-installer-<template>-<store hash>.iso`, so the name alone says which template an ISO is for. Today an ISO's name carries only its store hash, and nothing says which pin it came from.
- **ISO states**, on the template's card:

  | State | Means |
  |---|---|
  | **current** | Its pin is the template's current pin |
  | **stale** | The template's pin has moved since it was built |
  | **uploaded** | Proxmox has a copy, which can be shown alongside the other states |
  | **unknown** | No `.json`, for example the ISO in `build/` from before this plan. It is shown, but can't be used for a template build unless `--from-iso` is given `--allow-unknown` from a terminal |

  A template build from an ISO refuses one whose pin doesn't match the template's.
- **Space.** Each ISO is about 1.4 GB, and each release's build needs several GB of Nix store. On the UI machine, `build/` is on its data disk (3.12), and `/nix` stays on its root disk. Before building, the run checks free space on both. It refuses below `iso_build_min_free_gb` for `build/` (default 10) or `nix_build_min_free_gb` for `/nix` (default 8), both set per site, naming **Clean up**. Clean-up's garbage collection keeps `/nix` in bounds. Phase 4 measures the root disk's peak use during a build. If 20 GB turns out too tight, growing the UI machine's root disk is the fallback (decision 17).
- **Clean-up** (decision 18) runs after every successful ISO build, and can also be run on its own (**Clean up**, or `bootstrap.sh --clean`). It keeps, for each template:
  - the newest current ISO;
  - the ISO its template VM was built from, according to the VM's notes;
  - any ISO a run is using.

  It removes every other `nixos-installer-*` file from `build/`, and from Proxmox's ISO storage. It never touches files there that don't match that pattern. Then it runs `nix-collect-garbage --delete-older-than 14d`. The run lists everything it removed.
- **Time.** Compressing the ISO is CPU-heavy, so a build on the UI machine's 2 cores takes minutes to tens of minutes. The run console shows the build's progress as it does for any run. Stopping the run stops the build, and leaves no partly written ISO, because the file is copied into `build/` only when it's complete.

#### Rebuilding a template

This means building the same template again under the same VM ID, to take a newer pin (3.10) or changed build settings. It replaces the template VM only. **No host changes.** A host made from the old build keeps its disk, and takes the new pin through `nixos_update`.

- **Linked clones.** On LVM-thin, clones don't depend on their template once made ([TEMPLATE-IP.md](../TEMPLATE-IP.md#phase-0-results-2026-12-18), phase 0). So a rebuild is allowed whatever was cloned from it. The UI asks for the template's name to be typed, and says that its hosts are unaffected. The UI's guard today refuses while any VM tagged `nixlab` exists ([template.py](../../../ui/server/template.py) `guard`). With several hosts deployed, that means it is always refused, so the guard becomes **per storage**:
  - LVM-thin: allowed, with the typed confirmation;
  - storage that records a parent (ZFS, directory): refused while a disk references `base-<id>-disk-*`, as today, naming those VMs.

  Only VMs tagged `tpl-<name>`, or with such a disk, are listed, not every `nixlab` VM.
- **The rebuild runs in this order**, and the old build is destroyed only after the new one has been built and checked:
  1. Build into a second scratch ID, kept for builds (`template_build_vm_id`, default 998, which the site can change). It gets the `nixlab-template` tag, so the failure handling below applies to it. Then check it, which clones it to the check ID, 999.
  2. Destroy the old template VM.
  3. Clone the new build to the template's VM ID, then convert it to a template. Proxmox can't renumber a VM, so it's a full clone.
  4. Destroy the scratch build.

  A failure at any step before 2 leaves the old template as it was. This replaces `bootstrap.sh --force`'s "destroy first, then build" for templates that are in use. `--force` stays for a template that isn't.

#### Failures

- **Build failed** (its VM ID exists, not a template, tagged `nixlab-template`): the card says which step failed, and links to the run. **Build** again destroys that VM first, with no typed confirmation, because it was never a template and nothing was cloned from it. A VM at that ID *without* the tag is never touched. The build refuses, naming it, because it might be someone else's VM.
- **Check failed:** the template stays built but unchecked, so it can't be used. The card shows the failing step. The usual fixes are a different pin (an older revision of the branch) or a code fix, then **Build** again.
- **Removing a template that was built but never used:** drop it from `site/templates.yaml`. The validator then reports its VM as an orphan template, and the Templates page offers **Destroy** (admin, typed name). Retiring a template that is in use is section 6.

#### From a terminal

```bash
scripts/template-pin nixos-26.11            # prints the nixpkgs: block for the branch head
$EDITOR <networks>/site/templates.yaml      # add the template: release, pin, vm_id, settings
ansible-playbook playbooks/validate-network.yaml   # site files are checked with the networks
git -C <networks> commit -am "Add template nixos-2611"   # then make and select a release
./bootstrap.sh --template nixos-2611        # build; runs check-template.yaml afterwards
```

### 3.12 The UI machine's data disk

The UI machine gets a data disk for `/var/lib/nixlab`, like the hosts whose data is worth keeping. This does three things:

- the **root disk stays the template's**, so the UI machine can be moved to a new template (3.13), or replaced, without its state going anywhere;
- **ISO builds can't fill the disk the UI runs from**;
- the UI's state is **one disk**, which can be snapshotted on its own before risky work, such as the UI machine's own template move.

**Where things go**

| Path | Disk |
|---|---|
| `/var/lib/nixlab`: the code checkout and its `build/`, the network repository and release checkouts, runs, accounts, locks, the bootstrap set | **data disk** |
| `/nix`, the system, `/etc/nixos` | root disk (the template's) |

`/nix` stays on the root disk. It holds the running system, so moving it is more involved than the space is worth. Garbage collection after each ISO build keeps it in bounds (3.11, "Building the ISO").

**Settings and configuration**

- `ui-host/settings.yaml` gains `data_disk: {size_gb, storage}`. The defaults are 60 GB on the UI machine's `storage`, and both can be overridden.
- `ui-host.yaml` passes it to `proxmox_vm` as `proxmox_vm_data_disk`, with serial `nixlab-data`, the way host deploys do. `proxmox_vm` adds and grows the disk. `nixos_base` formats it only if it has no file system, as for hosts.
- The UI machine's NixOS configuration ([ui-host/configuration.nix.j2](../../../ui-host/configuration.nix.j2)) mounts it at `/var/lib/nixlab` with `nofail`. The UI service, its timers and the daily pin check (3.10) get `requires` and `after` on the mount. Without the disk they fail, rather than start on an empty `/var/lib/nixlab` on the root disk.
- A **new** UI machine (`install-home-core.sh`, or `ui-host.yaml` with no VM yet) gets the disk before anything is written to `/var/lib/nixlab`, so it needs no migration.

**Moving the existing state** happens once, on today's UI machine, in `ui-host.yaml`. It's a run from a workstation, and the UI is down while it runs. The playbook decides what to do from what it finds:

| `/var/lib/nixlab` is on | Data disk | Action |
|---|---|---|
| the data disk | — | Nothing to move |
| the root disk | new or empty | Move (below) |
| the root disk | has files | Stop, and list them. Never merge two copies of the state |

The move:

1. **Refuse if a run is in progress** (any lock held in `/var/lib/nixlab/.locks`).
2. Add the disk, then format it and mount it at `/mnt/nixlab-data`.
3. Stop the UI service and its timers.
4. Copy with `rsync -aHAX --numeric-ids`, then run the same `rsync` with `--dry-run --checksum`, which must find nothing left to copy.
5. Rename the old directory to `/var/lib/nixlab.pre-data-disk` and unmount the new disk. Then switch to the configuration that mounts it at `/var/lib/nixlab`.
6. Start the UI and check it: the HTTPS login page answers, the network repository's `git status` and selected release are unchanged, and the run history lists the same runs.
7. **On failure** after step 5: stop the UI, unmount the disk, rename `/var/lib/nixlab.pre-data-disk` back, switch to the previous generation, and start the UI. The data disk is left as it is, for inspection.

The old directory is kept. The run says how large it is, and how to remove it once the UI has been used for a while: `ui-host.yaml -e ui_host_remove_old_state=true`. That removes only `/var/lib/nixlab.pre-data-disk`, and only while `/var/lib/nixlab` is mounted from the data disk.

### 3.13 The UI machine's own template

The UI machine is a clone of the template too, but it isn't in any network file. It is deployed by `ui-host.yaml` alone, from a workstation, and never by a run in the UI ([HOME-CORE.md](../HOME-CORE.md), 2.1). So the template machinery reaches it through `ui-host.yaml`:

- **Its template:** `template:` in `ui-host/settings.yaml`. Unset, it uses the site's default.
- **`stateVersion`.** `ui-host.yaml` installs `common.nix` itself, so it must also write `state-version.nix` if it is missing, using the same task as `nixos_base` (3.4). This ships **in the same phase as the change to `common.nix`** (phase 3). Otherwise the UI machine's next build fails on the missing import.
- **Adoption and the pin** work as for hosts: a `ui-host.yaml` run adopts it (section 5) and records the tag and notes. It stays "adopted, not pinned" until it is pinned on purpose.
- **Updating and moving:** `ui-host.yaml -e nixos_update=true` or `-e template_move=true`. Both run the move's steps (4.3), with these changes:
  - the snapshot covers both of its disks, the root disk and the data disk (3.12);
  - the checks are the UI's own: the HTTPS login page, the service, and the network repository's state;
  - the UI is down from the switch until those checks pass.

  The UI's host panel never offers this action for its own machine.

## 4. Moving a host to another template

### 4.1 What "non-destructive" means

A move never:

- clones, destroys or recreates the VM, or detaches, resizes or reformats a disk;
- changes `stateVersion`, the address, the network, the secrets or the certificates;
- switches the VM, stops a service or reboots before the new configuration has **built** on it. Before then, only what a plain deploy writes changes: the files in `/etc/nixos` (copied aside first, and put back if the build fails), the certificates and settings a deploy renews anyway, and `/nix/store`;
- removes the way back before the run has finished and the host has passed its checks.

It can always be undone in two ways. One is the NixOS generation before the move, which brings back the software but not data that services migrated. The other is the **Proxmox snapshot** taken first, which brings back everything, including data written since.

### 4.2 The file change

Set `template:` on the host, or on its network, and commit. As with every other change, **the files say where the host should be, and a run makes the VM match** ([MOVE-HOST.md](../MOVE-HOST.md#3-design)). Until the run, plain deploys of the host stop with the "template move pending" message (section 3.6), so nothing upgrades by accident.

### 4.3 `move-template.yaml -e network=<n> -e host=<h>`

One host per run. It is `deploy-host` with three extra steps around it, so the host's own role runs as usual. That matters for roles that handle their own restarts: OpenBao is restarted and unsealed by `roles/openbao`, and app settings go through their health check.

1. **Preflight** (nothing changes):
   - The VM exists. This playbook never creates one; a missing VM is an error, not a clone.
   - The host's file doesn't move it to another address or network. A move and a change of address are separate runs.
   - It passes the MAC check, and its `nixpkgs.json` (or adoption, section 5) says what it runs now.
   - The target template is a forward move, within the release-skip rule.
   - The host type evaluates on the target release (section 3.9).
   - Every disk is on storage that can snapshot (LVM-thin, ZFS, Ceph). A data disk on directory storage stops the move and says to use a backup instead (decision 5).
   - There is enough free space on the thin pool for the snapshot.
2. **Build exactly what will be switched to, without switching.**
   - Record the generation the VM runs now: the number of the `system-<N>-link` that `/nix/var/nix/profiles/system` points to. Step 7 returns to exactly this generation.
   - Copy `/etc/nixos` to `/etc/nixos.pre-move`.
   - Fetch the target pin and check its hash (3.4). Write the target `nixpkgs.json` into `/etc/nixos`, so `common.nix` pins as it will after the move.
   - Run the host's normal deploy (`host_deploy` → role → `nixos_base`) with `nixos_base_build_only: true`. It renders every file as a plain deploy does, runs `nixos-rebuild build -I nixpkgs=<its store path>`, and stops there. The result is kept as a garbage-collection root (`/nix/var/nix/gcroots/nixlab-move`), and its store path is what step 4 switches to. So the system that is switched to is the one that built here, not a second build.
   - If anything fails, `/etc/nixos.pre-move` is put back, and the run stops. The running system and its services are untouched.
3. **Snapshot.** `POST /nodes/<node>/qemu/<vmid>/snapshot` with `snapname: nixlab-pre-<template>-<date>` and `vmstate: 0`, a disk-only snapshot that is crash-consistent. Before taking it, the role's services are stopped if the role says it is safe to do so (`<type>_move_quiesce`; for postgres and gitea, yes; decision 5). The snapshot's description names the run and the source and target templates. If taking the snapshot fails, any services stopped for it are started again, and the run stops with nothing else changed.
4. **Switch** to the result built in step 2, not a fresh build: set it as the system profile (`nix-env -p /nix/var/nix/profiles/system --set <result>`) and run its `bin/switch-to-configuration switch`. `nixos_base`'s own app settings rollback ([app-settings-health.yml](../../../roles/nixos_base/tasks/app-settings-health.yml), which uses `--rollback`) is turned off during a move. The health check runs in step 5 instead, and a failure goes to step 7, so a move never rolls back twice. The release changes the kernel, so then **reboot** the VM and wait for it on its address. Reboot is the default (decision 7), so the move ends on the kernel it will boot with next time. After the reboot, run the role's **after-reboot steps**, `tasks/after-reboot.yml` if the role has one. For `openbao`, these unseal it with the tasks `restart.yml` already uses, because a reboot seals OpenBao and the role's own restart handling ran before the reboot. Roles without such a file have nothing to do.
5. **Verify.** The role's checks (app settings health, its ports from `ports.yml`), `nixos-version` reporting the target release, `stateVersion` unchanged, and `systemctl --failed` empty.
6. **On success:** update the `tpl-` tag, and record the move in the Proxmox notes. The snapshot **is kept**. The run prints how to remove it, and the UI lists it on the Templates page with a **Remove snapshot** action. Removing it is never automatic (decision 8). Phase 0 showed that a disk on LVM-thin can grow while it has snapshots, so a kept snapshot doesn't block a later deploy's data disk change.
7. **On failure once step 4 has started:** switch back to the generation recorded in step 2 (`nix-env -p /nix/var/nix/profiles/system --switch-generation <N>`, then that generation's `bin/switch-to-configuration switch`), and put back `/etc/nixos.pre-move`, which holds the previous `nixpkgs.json`. Never `nixos-rebuild switch --rollback`: it counts back from whatever is current, so if step 4 failed before its switch, it would go one generation too far. Then reboot, run the after-reboot steps, re-run the checks, and fail the run with what broke. The snapshot is kept. If the checks fail again after the rollback, the run says so plainly, and names the snapshot as the way back. That happens, for example, when a service refuses data the new version had already migrated. **Rolling back to the snapshot is offered, never done automatically**, because it throws away anything written since step 3. In the UI it is a guarded action that asks for the host name to be typed; in a terminal it is `move-template.yaml -e rollback_snapshot=<name>`. Proxmox restores the VM's configuration with its disks, including the tags, but **not the notes** (phase 0). So the run always rewrites the notes' `nixpkgs:` line from the restored `nixpkgs.json`, and checks that the `tpl-` tag names the source template. A disk grown after the snapshot is back to its old size, and the next deploy grows it again.

A revision update within one release (`-e nixos_update=true`, section 3.6) is the same run: it is a move from a template to itself, with snapshot, build, switch and verify.

### 4.4 Order within a network

One host per run, and in an order the operator chooses. The UI suggests this order:

1. hosts that nothing `uses` (leaves first, from [HOST-DEPENDENCIES.md](HOST-DEPENDENCIES.md)'s graph);
2. then the hosts they depend on;
3. **the router last.** While it reboots, the whole isolated network is cut off, including the deploy's own path to every other host.

OpenBao hosts seal when restarted. `roles/openbao` unseals them, but a network's other hosts can't renew tokens during the move, so it goes in a quiet moment. The UI names this.

**A network at a time**, for revision updates within one release only, not for release moves: `move-template.yaml -e network=<n> -e nixos_update=true -e hosts=all` runs the single-host run (4.3) for each host still behind its pin, one after another, in the suggested order, and stops at the first failure. Each host still gets its own snapshot, checks and rollback. The UI offers it as **Update all hosts on &lt;template&gt;**, with the order shown before it starts. A pin updated every few weeks would otherwise mean one run per host each time.

### 4.5 Replacing a host instead (not in this plan)

Some template changes can't be applied in place: a different disk layout, firmware (BIOS → UEFI), or a root disk size that has to shrink. For those, a host would be **replaced**: a new VM from the new template, with the data disk copied or reassigned and the old VM stopped and renamed but kept. That touches identity, secrets, certificates and disks, so it needs its own plan. This plan keeps it possible: templates may differ in build settings, and section 3.6 never treats a build-setting difference as needing a move. Nothing in sections 3–4 assumes a host only ever moves in place.

## 5. Adopting today's hosts

The first release of this plan must change **no VM**. Today's state is described as a template:

1. **Phase 0 inventory** (read-only, SSH, `-e` limited to `home`, `lab` and `workstation-lab`; **never** `agent-developer` or VMs 301–310). For each host, record `nixos-version`, the channel revision (`nix-instantiate --eval -E '(import <nixpkgs> {}).lib.version'`) and `stateVersion`. It should show every host on `cf9d2fb`. Any host that isn't was updated by hand. It also records each VM's channel URL.
2. `site/templates.yaml` gets `nixos-2605`: VM 110, `release: "26.05"`, pinned to `cf9d2fb`, the revision every build of VM 110 has used, with the `narHash` from today's `flake.lock`. The code's `flake.lock` is not updated.
   VM 110 has no `nixlab-template` tag or notes, so it would count as unchecked (3.11). `check-template.yaml -e template=nixos-2605 -e adopt=true` runs the usual check on a scratch clone. It confirms that the clone reports `cf9d2fb`, and that it has no `state-version.nix`, which builds from before this plan don't have. Then it adds the tags and the notes (`built=unknown`, `checked=<date>`) to VM 110, without rebuilding it. Until VM 110 is rebuilt, new clones of it get `state-version.nix` from their first deploy (3.4), with `"26.05"`, the only release a build from before this plan can have.
3. On a host's first deploy after this ships, with no `nixpkgs.json` yet: if `nixos-version` is release 26.05 and the host resolves to `nixos-2605`, the deploy **adopts** it. It writes `state-version.nix` if missing and tags `tpl-nixos-2605`, but **leaves the VM's nixpkgs alone**: no `nixpkgs.json` is written, and the build uses the VM's channel as today. The host is "adopted, not pinned", and the UI shows its revision.
4. Pinning an adopted host to the template's revision is `-e nixos_update=true`, the same snapshot-protected run as a move. Hosts get pinned one at a time, when the operator chooses.

So after phase 3, a plain `deploy-network` on any network produces the same NixOS generation on every host as it does today. The only changes are a new file in `/etc/nixos` (`state-version.nix`, with the value already in effect) and a tag.

## 6. Retiring a template

A template can be destroyed once **no host's file resolves to it** (the validator says which hosts still do). Its linked clones on LVM-thin keep working ([TEMPLATE-IP.md](../TEMPLATE-IP.md#phase-0-results-2026-12-18)). On other storage, Proxmox refuses while linked clones use its base disk, and the UI's guard already explains this. Hosts can still *run* a retired template's release, as recorded in their tags, until they are moved. The UI flags those hosts, because their release will eventually stop receiving security updates.

## 7. Alternatives considered

- **Keep channels, and set the channel URL per template** (`nix-channel --add https://nixos.org/channels/nixos-26.11 nixos`). It is closest to today, but a channel follows the release branch, so two hosts on one template drift apart depending on when each ran `--update`, and nothing in git says what a host runs. Rejected as the default; phase 0 still tries it as the fallback if `fetchTarball` pinning misbehaves on the VMs (decision 1).
- **Building the ISO on another machine** instead of the UI machine. A Nix remote builder (`--builders ssh://…`) on a bigger VM or workstation keeps the UI machine small, but needs a builder that's running and trusted. A temporary builder VM, cloned from the template, used for one build and destroyed, needs nothing to stay running, but has more steps that can fail. CI on a `gitea_runner` would need a runner outside agent-developer, which is off-limits here. All three are kept as fallbacks if ISO builds on the UI machine turn out too slow or too heavy on disk. Each would replace only the build stage: the `.json` file, the ISO states, upload and the template build stay as they are.
- **No ISO: a Proxmox image built by Nix.** nixpkgs can build a ready-made Proxmox VM image (`proxmox-image`, a VMA), which the API restores straight into a template (`archive=` when creating a VM). That removes the installer, the SSH install, partitioning and the build address, and makes templates more reproducible. But building a disk image normally runs a VM inside the build, which needs KVM. The UI machine is a VM whose CPU type (`x86-64-v2-AES`) doesn't pass virtualization through, so builds there would be very slow or fail without nested virtualization. It would also replace `create-template.yaml` and `install-nix.yaml` entirely. It's a candidate for a later plan, not this one.
- **Flakes on the VMs** (`nixos-rebuild --flake`), with each host a `nixosConfigurations` output. This is the most reproducible option, but it changes how every role's files are installed and built ([nixos-module skill](../../../.claude/skills/nixos-module/SKILL.md)), which is a much larger change than templates need. It remains a possible later step, and the pin in section 3.4 is a step towards it.
- **Moving hosts by recloning** from the new template, with data copied across. See section 4.5. Upgrading in place keeps the VM's identity, disks, host keys and certificates, which is what makes it non-destructive.
- **Templates in the code repository** (`proxmox/vars.yaml`, with one flake input per template). This was this plan's first version. Rejected: templates are facts about this site, not code. Defining one would mean a code change, which the UI can't make, and a `git pull` of the code could conflict with it. Releases wouldn't pin it either.
- **Site settings in `networks/home.yaml`.** Rejected: they aren't about one network, and a site without a home network file (or one being destroyed) would lose them.
- **The template per host recorded only in Proxmox**, not in the files. Rejected: the files are the source of truth for everything else, and the UI's editor and review then show template changes like any other change.
- **`template:` meaning "only for new clones"**, with releases managed elsewhere. Rejected: it splits one question ("what is this host?") over two places, and a host's Proxmox image matters only at clone time anyway.

## 8. Decisions

All were taken as recommended on 2026-12-20. Decision 17 was settled earlier the same day, in favour of the data disk. The alternatives are kept for the record.

1. **How the VM gets its nixpkgs.** Decided: `fetchTarball` of the template's pinned revision with its `narHash`. The checked store path is passed as `-I nixpkgs=` and set in `nix.nixPath`, along with the NixOS revision and version suffix, with channels disabled, and only on VMs that have `nixpkgs.json` (section 3.4). Phase 0 tests it on a throwaway VM before anything is built on it; if it misbehaves there, the per-template channel URL is the fallback, and this decision is revisited. Alternatives: per-template channel URL; flakes on the VMs (section 7).
2. **A plain deploy of a host whose template differs from what it runs.** Decided: stop for that host, naming the move. Alternative: deploy with the old release and warn. That one is quieter, but the files then say something that isn't true until someone notices.
3. **Revision updates within one release.** Decided: explicit (`-e nixos_update=true`, snapshot-protected), never with a plain deploy. Alternative: plain deploys follow the pin. That gets security fixes out sooner, but every pin update then becomes an unprotected upgrade of every host.
4. **Skipping a release in one move.** Decided: refused unless the host sets `skip_release_check: true`.
5. **Snapshot consistency.** Decided: stop the role's services first where the role says it is safe (postgres, gitea, garage, nats), so the snapshot is clean; otherwise take a crash-consistent snapshot. A disk on storage that can't snapshot stops the move. Alternative: also allow `vzdump` as a slower fallback for such disks.
6. **Template build lock.** Decided: keep one `template.lock` for every template build for now. Building a template no host is being cloned from could run beside network runs, but that is an optimisation for later.
7. **Reboot after a release move.** Decided: yes, always, so the move is verified on the kernel and initrd it will boot with next time.
8. **Snapshot clean-up.** Decided: never automatic. They are listed in the UI and removed by hand, one at a time or with **Remove snapshots older than…** (the age given, the list shown before anything is removed). LVM-thin snapshots cost pool space as the VM writes, so the Templates page shows each one's age, and warns after 14 days.
9. **Template ID range.** Decided: 9000–9099 as a default the site can change, with VM 110 kept where it is.
10. **Where site settings and templates live.** Decided: `site/` in the network repository, released with the network files (3.1). Alternatives: a settings file on the UI machine outside git, like `ui-host/settings.yaml`, which is simpler but neither versioned nor pinned by releases; or keeping `proxmox/vars.yaml` and adding a local override file next to it.
11. **Pin freshness.** Decided: a daily check that prepares a draft and never commits, with attention after 14 days behind. Alternatives: notify only, with no draft; or open a pull request on the network repository's remote once one exists.
12. **`proxmox/vars.yaml` during the change.** Decided: removed in phase 2, after `scripts/site-settings-init` has written the site files and they've been committed. Playbooks then stop if the site files are missing, naming the script. Alternative: read it as a fallback layer for one release, with a warning.
13. **Only checked templates can be used.** Decided: yes, for new clones, move targets and the default, with `-e template_unchecked=true` as a terminal-only override for testing. Alternative: warn only.
14. **Scratch VMs for builds and checks.** Decided: two IDs, 998 for a build being prepared and 999 for checks (both set per site), and the template build address, all used only under the template lock.
15. **Rebuilding an in-use template.** Decided: build into the build scratch ID (998), check it, then replace the template (3.11), with the per-storage guard. Alternative: keep `--force`'s destroy-first behaviour, and rely on the typed confirmation alone.
16. **Who may build and upload an ISO.** Decided: operators as well as admins. Neither stage touches any VM or the template. Building a template from an ISO stays admin-only. Alternative: admin only, as template builds are today.
17. **Room for ISO builds on the UI machine.** Decided: a data disk for all of `/var/lib/nixlab` (3.12), which keeps the root disk the template's and the UI's state separate from the system. `/nix` stays on the root disk. Fallback, if phase 4 shows the root disk too tight for builds: grow the root disk as well. Rejected: growing only the root disk, which was this plan's earlier recommendation. It makes the UI machine the only VM whose root disk differs from its template, and leaves its state mixed with the system.
18. **ISO clean-up.** Decided: automatic after each successful build, keeping what is current or in use, and listing what it removed. Alternative: only when **Clean up** is pressed.

## 9. Phases

- **Phase 0: inventory and checks, read-only.**
  - Record release, revision and `stateVersion` for each host on `home`, `lab` and `workstation-lab` (section 5, step 1).
  - Confirm the token's `GET /access/permissions` includes `VM.Snapshot` and `VM.Snapshot.Rollback` on `/vms`. `PVEVMAdmin` has both.
  - On a throwaway clone (VM 900+): try decision 1's pin (`fetchTarball` with `narHash`, `-I nixpkgs=`, `nix.channel.enable = false`). Check that a manual `nixos-rebuild` on the VM agrees with the deploy's.
  - On the same clone:
    - read the version suffix and revision the channel build reports (`nixos-version --json`);
    - confirm that `fetchTarball` accepts the `sha256-…` hash;
    - build the system from the channel and from the pin at `cf9d2fb`, both with the pinning options off, and compare the two store paths (3.4). They must be the same. Then build it pinned, and note that it differs only by the pinning options;
    - on a throwaway host in an isolated network's LAN, and one in its DMZ, fetch the pin's archive from GitHub (3.4, "Where the source comes from").
  - Take a snapshot and roll it back through the API on LVM-thin, with a data disk attached. Check that the tags and notes come back with it. With a snapshot present, try growing the data disk.
  - Confirm that the notes of a VM that is a template can be edited through the API, which section 5 needs for VM 110.
  - Destroy the throwaway VMs.
- **Phase 1: the UI machine's data disk** (3.12). First, because it doesn't depend on anything else in this plan, it protects the UI's state before the bigger changes, and the first ISO build on the UI machine (phase 4) needs it.
  - `data_disk` in `ui-host/settings.yaml`, `ui-host.yaml` passing it to `proxmox_vm`, the mount and the `requires` in `ui-host/configuration.nix.j2`, and the move with its checks, rollback and `ui_host_remove_old_state`.
  - Test on a throwaway UI machine (VM 904, `nixlab-ci`, as in [TEMPLATE-IP.md](../TEMPLATE-IP.md) phase 4), from scratch copies of the network files. Create it without the disk, use it (a commit, a release, a run), then run the move. Check the UI's state afterwards. Run again: nothing to move. Force a failure at step 6, and check the rollback. Destroy it.
  - Then today's UI machine (VM 101). It's a `ui-host.yaml` run from a workstation, with the UI down for the copy, so **ask first, and pick a quiet time**. Back up from the UI's Secrets page first.
- **Phase 2: defaults, site settings and templates as data.**
  - `proxmox/defaults.yaml` (defaults only), `site/proxmox.yaml` and `site/templates.yaml` with their schema, and `nixlab_settings.py` with the merge, the checks and where each value came from.
  - `playbooks/tasks/settings.yml` replaces every `vars_files: ../proxmox/vars.yaml`. The UI server and `install/home_core.py` use the same loader.
  - `scripts/site-settings-init` writes the site files from today's `vars.yaml`. Run it, review the files, commit them to the network repository, then remove `vars.yaml` (decision 12).
  - `nixos_templates.py` (resolution, `nixlab_template`, release ordering, the EOL rule), and `scripts/template-pin`.
  - Every reader of the `template_*` scalars moved to it: `proxmox_vm`, `create-template`, `install-nix`, `bootstrap.sh --template` (with `--override-input`), `ui-host.yaml`, `home_core.py`, `ui_host.py`, `networks.py`, `template.py`. The installer's address comes from the build environment.
  - Done when: no behaviour changes, a template build from the site files produces the same nixpkgs as before (`cf9d2fb`), the unit suite passes, and a grep for `vars.yaml` and every old key in section 3.1's mapping finds nothing outside `docs/` and `scripts/site-settings-init`.
- **Phase 3: `template:` in network files, `stateVersion`, adoption.**
  - The `template` key on networks and hosts, with validation (3.7), the schema and `networks/README.md`.
  - New clones use their template.
  - `state-version.nix` (install-nix and `nixos_base`); `common.nix` stops setting `stateVersion`.
  - `nixpkgs.json` read in `identity.yml`, adoption (section 5), `tpl-` tags and the `nixpkgs:` line in the notes. `common.nix`'s pinning only when `nixpkgs.json` exists.
  - `ui-host.yaml` writes the UI machine's `state-version.nix`, and adopts it (3.13), **in this same phase**.
  - Test on a throwaway copy of `networks/examples/test.yaml`, then by redeploying `home.nats`. The second deploy must make no new generation.
- **Phase 4: a second template.**
  - The template states, notes and tags; `check-template.yaml`; the rebuild through the scratch IDs, and the per-storage guard in `template.py` (3.11).
  - Run the adopt check on VM 110 (section 5, step 2) **before** turning on decision 13's rule, so new hosts on `nixos-2605` can still be cloned in between.
  - The ISO stages: `bootstrap.sh --iso-only`, `--upload-only`, `--from-iso`, `--clean` with `--template`; the `.json` file; per-template ISO names; the `iso` lock; the free-space check; clean-up.
  - Build `nixos-2611`'s ISO on the UI machine, from a terminal there (its data disk is in place from phase 1). Time it, and record the peak use of `/nix` and of the data disk. If the root disk is too tight, take decision 17's fallback before going on.
  - Add `nixos-2611` to `site/templates.yaml` with `scripts/template-pin nixos-26.11`, then build and check it at VM 9011 with `bootstrap.sh --template nixos-2611`.
  - Rebuild VM 110 (`nixos-2605`) through the new rebuild path, with its hosts running. Confirm afterwards that every host still boots and deploys unchanged. **Ask first. No agent-developer host is touched or redeployed for this.**
  - The evaluation check (3.9), and whatever release fixes the roles need.
  - Per-release app settings catalogues.
  - Deploy a throwaway host from it, and check that its `stateVersion` is `"26.11"`.
- **Phase 5: the move.**
  - `move-template.yaml` (4.3), with snapshot, build, switch, reboot, verify and rollback, and `-e nixos_update=true`, including `-e hosts=all` (4.4).
  - `nixos_base_build_only` and switching to a given result in `switch.yml`; turning off the app settings rollback during a move.
  - The role after-reboot steps, `openbao`'s first; `ui-host.yaml`'s `nixos_update` and `template_move` (3.13).
  - `scripts/check-eval.sh` and its Tests tab entry (3.9).
  - Test on throwaway VMs only: a 26.05 webserver, a 26.05 postgres with a data disk, and a 26.05 `openbao`, each moved to 26.11. The UI machine's move is tested on a throwaway UI machine. Then force a failure (a role that doesn't evaluate; a service that fails its check) and confirm the automatic rollback and the kept snapshot. Then roll a snapshot back.
- **Phase 6: UI.**
  - The Templates page, the editor fields, the review list, the host panel, the `template-move` run, the snapshot list with its remove and roll-back actions.
  - **New template…**, template edits and the Site settings page (3.8).
  - Pin age, the GitHub comparison, end of life and **Update pin…** (3.10).
  - **Update all hosts on &lt;template&gt;** and **Remove snapshots older than…**.
  - Check the pages in the headless browser harness.
- **Phase 7: rollout.**
  - Pin adopted hosts one at a time with `nixos_update`, `home.nats` first. Pin the UI machine after a few hosts have gone well, with `ui-host.yaml -e nixos_update=true` from a workstation. **Ask first.**
  - Then decide which hosts move to 26.11, and in what order (4.4).
  - Each move is its own run, chosen by the operator. **No move runs against `agent-developer` from this work.**
- **Phase 8: ISO management in the UI and the daily check.** Not needed for a second template, which phase 4 builds from a terminal, so it comes after rollout.
  - The ISO list on each template's card, **Build ISO**, **Upload**, **Build template from this ISO**, delete and **Clean up**, and free space. The `iso-build` and `iso-upload` runs, and `template-build`'s `iso` option.
  - The daily check and its drafts (3.10).
  - Check the pages in the headless browser harness.

## 10. Tests

- `nixos_templates.py`: resolution order (host → network → default), unknown names, ID collisions with hosts and with each other, release ordering, the skip rule, and per-template defaults falling back to the top-level ones.
- Validator: each error and warning in 3.7, including "changing the default template moves N hosts".
- Deploy decision table (3.6) as a filter (`template_deploy_action(recorded, wanted, nixos_version)`) with every row tested, including same pin under another template name (re-tag only) and a VM newer than its pin. The playbook only branches on its result.
- The pin: `common.nix` rendered with and without `nixpkgs.json` (no pinning, no `nix.channel` change without it); the revision and version suffix come from the file; `switch.yml` passes a store path, never a URL; the `nixpkgs:` notes line is written and read back, and other note lines are kept.
- Scratch IDs: the build and check IDs differ, and neither may be a host's or a template's `vm_id`.
- Moves: an `after-reboot.yml` runs after the reboot and after a rollback's reboot; services stopped for a snapshot are started again when the snapshot fails.
- Moves, build and switch: step 2 writes the target `nixpkgs.json` before building, and the build-only deploy stops before switching; step 4 switches to step 2's result path, never a new build; a failed step 2 puts `/etc/nixos.pre-move` back; the rollback switches to the generation recorded in step 2 (including when step 4 failed before its switch) and the move never runs `--rollback`; the app settings rollback is off during a move; a host whose file changes its address is refused.
- `-e hosts=all`: hosts run in 4.4's order, only those behind their pin, it stops at the first failure, and it is refused for a release move.
- Pin drafts: a check writes one draft per template, a newer one replaces it, a draft whose `from` no longer matches is dropped, saving or dismissing removes it.
- UI machine: `ui-host.yaml` writes `state-version.nix` only when missing.
- `stateVersion`: `state-version.nix` is written when missing and never overwritten (template file run twice; existing file with another value is kept); a VM without the file whose `nixos-version` isn't 26.05 is stopped, not written.
- Tags: `tpl-` is a project kind; merging keeps other tags; one `tpl-` tag at a time.
- Settings: the three layers merge key by key; each value reports its source; a missing required site key names the file; an unknown key is refused; `site` can't be a network name, and `site/` isn't read as a network file.
- `scripts/site-settings-init`: from today's `vars.yaml`, writes only values that differ from the defaults, and running it twice changes nothing.
- Pins: `template-pin`'s output parses and validates; the ISO build stops on a `narHash` mismatch (with a stubbed `nix`).
- The EOL rule for `YY.05` and `YY.11`, and an `eol:` override.
- Freshness: the attention rules in 3.10 for given dates and comparison results; GitHub unreachable keeps the last result; the scheduled check writes a draft and never commits.
- Template states (3.11) from notes, tags and the site file, including stale and failed builds; a host on an unchecked template is refused; a `nixlab-template` VM is never pruned or counted as a linked clone; the guard per storage type; a build refuses a VM at its ID without the `nixlab-template` tag; the default change with **Pin current hosts** writes `template:` only where it's missing.
- ISOs: a build writes the `.json` file and names the ISO after its template; states (current, stale, uploaded, unknown) from the `.json` file, the site file and Proxmox's ISO list; `--from-iso` refuses a pin mismatch, and an unknown ISO without `--allow-unknown`; the free-space check refuses below the threshold; clean-up keeps the newest current ISO per template, the one each template VM was built from and any in use, and never removes a file that doesn't match `nixos-installer-*`; the `iso` lock's exclusive and shared holders; the new run kinds pass the right arguments, and `iso-build` is allowed for operators (decision 16).
- UI machine data disk: the settings' defaults and overrides; the decision table in 3.12 (state on the data disk; on the root with an empty disk; on the root with a disk that has files) as a filter, with every row tested; the move refuses while a lock is held; `ui_host_remove_old_state` removes nothing unless `/var/lib/nixlab` is mounted from the data disk; the UI service's unit `requires` the mount.
- Move preflight: storage that can't snapshot, a backwards move, a skipped release and a missing VM are each refused before anything changes.
- UI: template status with several templates, hosts on each from tags, pending moves, and the guards on `template-move` and snapshot roll-back.

## 11. Development plan

The phases in section 9 are split here into **features** (F1–F17), each with its own **stories**.

- **A story** is one atomic change: one commit, or a small pull request. It comes with its own tests, from section 10, and leaves `main` working and deployable. A story never depends on a later story to be safe.
- **A feature** is a set of stories that delivers one capability. It is done when all its stories are, and when its "done when" holds.
- Stories marked **Live** touch a real VM. Throwaway VMs (900–904, and the scratch IDs 998 and 999) need no permission. Anything else needs the user to agree first, at a time they choose. **Nothing in this plan runs against `agent-developer` or VMs 301–310.**
- Story IDs (F5.3) are for commit messages and the Progress section: "Templates F5.3: …".

| Phase | Features |
|---|---|
| 0 | F1 Inventory and checks |
| 1 | F2 UI machine data disk |
| 2 | F3 Settings loader, F4 Site files and migration, F5 Templates as data |
| 3 | F6 `template:` in network files, F7 `stateVersion` file, F8 Record and adoption, F9 Pinning on the VM |
| 4 | F10 Template states and checks, F11 ISO stages from a terminal, F12 Rebuilding a template, F13 Second template and release support |
| 5 | F14 Moving a host |
| 6 | F15 UI for templates and moves |
| 7 | F16 Rollout |
| 8 | F17 ISO management in the UI and pin drafts |

### F1. Inventory and checks (phase 0)

Read-only facts, plus trials on throwaway VMs, that the later features depend on. No code changes except a read-only script.

| Story | Change | Done when |
|---|---|---|
| F1.1 | `playbooks/template-inventory.yaml -e network=<n>`: SSH to each host of `home`, `lab` and `workstation-lab`, recording `nixos-version --json`, the channel revision, the channel URL and `system.stateVersion`. It refuses `agent-developer` and VMs 301–310 by name and by ID. **Live**, read-only | A table per host is in a "Phase 0 results" section of this plan. Every host on `cf9d2fb` and `stateVersion` 26.05, or the exceptions listed |
| F1.2 | Check the token's `GET /access/permissions` for `VM.Snapshot` and `VM.Snapshot.Rollback` on `/vms` | Recorded in the results |
| F1.3 | Pin trial on a throwaway clone: `fetchTarball` with the SRI `narHash`; channel and pin builds with the pinning options off compared; a pinned build; a manual `nixos-rebuild` after the pinned switch agrees with the deploy; the version suffix and revision read | Same store path from both sources, or decision 1 revisited before F9 starts |
| F1.4 | GitHub reachability from a throwaway host in an isolated network's LAN, and one in its DMZ | Recorded. If either fails, F9.4 (the fallback) is required, not optional. **Both reach it: F9.4 is optional** |
| F1.5 | Snapshot trial on a throwaway VM with a data disk: snapshot and roll back through the API; tags and notes come back; grow the data disk while a snapshot exists | Recorded, and F14.10's message is needed or not |
| F1.6 | Edit a template VM's notes through the API (a throwaway template) | Recorded, for F10.4's adoption of VM 110 |
| F1.7 | Destroy the throwaway VMs, and update the Progress section | No VM in 900–904 left running |

### F2. UI machine data disk (phase 1)

Section 3.12. Done when the real UI machine runs from a data disk, with its state unchanged.

| Story | Change | Done when |
|---|---|---|
| F2.1 | `data_disk: {size_gb, storage}` in `ui-host/settings.yaml`, with defaults and overrides in `ui_host.py` | Unit tests for defaults and overrides |
| F2.2 | `ui-host.yaml` passes the disk to `proxmox_vm` (serial `nixlab-data`), and formats it only if it has no file system | A new throwaway UI machine gets the disk |
| F2.3 | `ui-host/configuration.nix.j2` mounts it at `/var/lib/nixlab` with `nofail`. The UI service and its timers get `requires` and `after` on the mount | Rendered configuration tested; the service doesn't start without the disk |
| F2.4 | The state location decision (3.12's table) as a filter | Every row tested |
| F2.5 | The move, steps 1–6: refuse while a lock is held, copy, check with `--dry-run --checksum`, rename, switch, check the UI | Works on a throwaway UI machine (VM 904) that was used first (a commit, a release, a run). **Live** (throwaway) |
| F2.6 | The rollback, step 7 | A failure forced at step 6 on VM 904 restores the old state |
| F2.7 | `ui_host_remove_old_state` | Removes nothing unless `/var/lib/nixlab` is mounted from the data disk (tested); works on VM 904 |
| F2.8 | `install/home_core.py` and a first `ui-host.yaml` give a new UI machine the disk before anything is written to `/var/lib/nixlab` | A fresh install on VM 904 has nothing to move |
| F2.9 | Move today's UI machine (VM 101), after a backup from the Secrets page. **Live: ask first, quiet time** | The UI works, and its runs, releases and repository state are unchanged |

### F3. Settings loader (phase 2)

Section 3.1. Done when every playbook, the UI server and the installer read merged settings through one loader. Until F5.6, the loader also gives the old variable names, so each story can move one reader at a time without breaking the rest.

| Story | Change | Done when |
|---|---|---|
| F3.1 | `proxmox/defaults.yaml` with every key in 3.1's mapping, and the schema in `proxmox/schema/` for `site/proxmox.yaml` and `site/templates.yaml`, with form hints | Schema tests |
| F3.2 | `plugins/filter/nixlab_settings.py`: merges the three layers key by key, reports each value's source, names the file for a missing required key, refuses unknown keys. For now it reads `proxmox/vars.yaml` as the site layer when there is no `site/` folder, and also gives the old names | Unit tests for every rule in section 10's "Settings" |
| F3.3 | `playbooks/tasks/settings.yml`, included first by every play instead of `vars_files: ../proxmox/vars.yaml`. One commit per group: the network playbooks; the OpenBao and postgres playbooks; `ui-host.yaml`; the `proxmox/scripts/` playbooks | Each group's syntax check and unit tests pass; `validate-network` output unchanged |
| F3.4 | The UI server (`app.py`, `networks.py`, `proxmox.py`, `template.py`) uses the loader | UI server tests pass; the UI shows the same VM list |
| F3.5 | The roles' defaults that repeat `vars.yaml` values (`proxmox_vm`, `router`) read the merged settings | Tests pass; rendered values unchanged |

### F4. Site files and migration (phase 2)

Done when this site's settings live in the network repository, and the code has only defaults.

| Story | Change | Done when |
|---|---|---|
| F4.1 | The checker skips the `site/` folder, and `site` can't be a network name | Tests |
| F4.2 | `validate-network` checks the site files with the networks. Release checkouts include `site/`. The UI reads the selected release's site files for Proxmox, and the branch's in the editor (3.1, "Which copy the UI reads") | Tests for each case, including no release selected |
| F4.3 | `scripts/site-settings-init`: writes `site/proxmox.yaml` (only values that differ from the defaults) and `site/templates.yaml` (`nixos-2605`, with the pin from `flake.lock`). Never commits | Tests: today's `vars.yaml` in, expected files out; a second run changes nothing |
| F4.4 | `install/home_core.py` writes the same site files from the settings it asks for | Install tests |
| F4.5 | The installer's address, gateway and DNS from the build environment; `bootstrap.sh` sets them from the merged settings | `installer/configuration.nix` has no address; an ISO built before and after has the same network settings |

### F5. Templates as data (phase 2)

Sections 3.1–3.2. Done when no code reads a `template_*` scalar, and a template build from the site files produces `cf9d2fb`.

| Story | Change | Done when |
|---|---|---|
| F5.1 | `plugins/filter/nixos_templates.py`: resolution with every layer, `nixlab_template(name)`, release ordering, the EOL rule, ID checks | Section 10's `nixos_templates.py` and EOL tests |
| F5.2 | `scripts/template-pin <branch> [<rev>]`: prints the `nixpkgs:` block, using the project's Nix image or native Nix | Output parses and validates (tested with a stubbed `nix`) |
| F5.3 | `bootstrap.sh --template <name>`: `--override-input` with the template's `rev`, `--no-write-lock-file`, the `narHash` check | A mismatch stops the build (stubbed); `flake.lock` untouched |
| F5.4 | `create-template.yaml` and `install-nix.yaml` take `-e template=<name>` and resolve `vm_id`, `vm_name` and build settings | Syntax check; a throwaway build at a spare ID matches today's. **Live** (throwaway) |
| F5.5 | The remaining readers move from the old names to `nixlab_template` and the new keys: `proxmox_vm`, `network_config`, `host_deploy`, `nixos_base`, `ui-host.yaml`, `ui_host.py`, `home_core.py`, `networks.py`, `template.py`. One commit per area | Tests pass; `validate-network` output unchanged |
| F5.6 | Run `scripts/site-settings-init`, then review the site files and commit them to the network repository. **Ask first** (it's the user's repository). Then remove `proxmox/vars.yaml`, the loader's fallback to it, and the old names | The phase 2 grep (section 9) finds nothing; playbooks without site files stop and name the script |

### F6. `template:` in network files (phase 3)

Sections 3.3, 3.5 and 3.7. Done when hosts can choose a template, and new clones use it.

| Story | Change | Done when |
|---|---|---|
| F6.1 | `template` on networks and hosts in the schema; the validator resolves `vm.template` (host → network → default) and refuses unknown names, listing the declared ones | Tests |
| F6.2 | No host `vm_id` on a template's; no two templates share an ID or name; the scratch IDs collide with nothing | Tests |
| F6.3 | The warning when the default changes for N hosts, and when a template has no hosts | Tests |
| F6.4 | `network_config_proxmox_errors` takes the set of templates: forward-only releases, the skip rule with `skip_release_check`, and the checks on templates used by hosts not yet created | Tests for each error |
| F6.5 | `host_deploy` passes `vm.template` to `proxmox_vm`, which clones it, checks its cloud-init drive and applies its defaults | Tests; a throwaway host clones VM 110 as before. **Live** (throwaway) |
| F6.6 | `networks/README.md` and the host-types skill document `template:` | Docs reviewed |

### F7. The `stateVersion` file (phase 3)

Section 3.4. One feature, because its stories must ship together: the change to `common.nix` breaks any VM that has no `state-version.nix`.

| Story | Change | Done when |
|---|---|---|
| F7.1 | `install-nix.yaml` writes `state-version.nix` with the template's release | Rendered and tested |
| F7.2 | `nixos_base` writes it only when missing, with `"26.05"`, and stops for a host without it that isn't on 26.05 | Section 10's `stateVersion` tests |
| F7.3 | `ui-host.yaml` writes it the same way, with the same task | Test: written only when missing |
| F7.4 | `common.nix` imports `./state-version.nix` and stops setting `system.stateVersion`. Merged only together with, or after, F7.1–F7.3 | A throwaway host and a throwaway UI machine deploy with no new generation. **Live** (throwaway) |
| F7.5 | `verify` fails if a host's `stateVersion` is newer than its release | Tests |

### F8. Record and adoption (phase 3)

Sections 3.4 ("The record"), 3.6 and 5. Done when every host deploys as today, and is tagged with its template.

| Story | Change | Done when |
|---|---|---|
| F8.1 | `template_deploy_action(recorded, wanted, nixos_version)`, the decision table in 3.6 | Every row tested |
| F8.2 | `identity.yml` reads `nixpkgs.json` after the MAC check and branches only on F8.1's result: stop for the host, re-tag only, adopt, or carry on | Tests for each branch |
| F8.3 | `tpl-` as a project tag kind in `proxmox_tags_*` | Tag tests: one `tpl-` tag at a time, other tags kept |
| F8.4 | The `nixpkgs:` line in the notes (`switch.yml`), including `rev=channel:<rev>` for adopted hosts, keeping other lines; read back by the validator | Notes tests |
| F8.5 | Adoption: a 26.05 host with no `nixpkgs.json` that resolves to `nixos-2605` is tagged and noted, and its nixpkgs is left alone | Tests |
| F8.6 | `ui-host.yaml` adopts the UI machine (3.13) | Test; a throwaway UI machine adopts |
| F8.7 | Phase 3's live test: a throwaway copy of `networks/examples/test.yaml`, then a redeploy of `home.nats`. **Live: ask before `home.nats`** | The second deploy of `home.nats` makes no new generation |

### F9. Pinning on the VM (phase 3)

Section 3.4 ("The pin"). Inert for existing hosts until F14 pins them. A new host is pinned by its first deploy.

| Story | Change | Done when |
|---|---|---|
| F9.1 | `common.nix` pins only when `nixpkgs.json` exists: `fetchTarball`, `nix.nixPath`, `nix.channel.enable = false`, the revision and the version suffix | Rendered with and without the file (section 10's pin tests) |
| F9.2 | `nixos_base` writes `nixpkgs.json` on a host's first deploy, from its template | Tests |
| F9.3 | `switch.yml` fetches the pin on the VM, checks its hash, adds the GC root, and passes the store path as `-I nixpkgs=` to the build and the switch (never a URL) | Tests; a throwaway new host is pinned, and a manual `nixos-rebuild` on it makes no new generation. **Live** (throwaway) |
| F9.4 | The fallback: fetch on the controller and `nix copy` to the VM when the VM can't reach GitHub. Required if F1.4 failed | Tests; works on the throwaway DMZ host |

### F10. Template states and checks (phase 4)

Section 3.11. Done when VM 110 is a checked template, and only checked templates can be used.

| Story | Change | Done when |
|---|---|---|
| F10.1 | Builds record the `nixlab-template` and `tpl-<name>` tags (`create-template.yaml`) and the notes line (`install-nix.yaml`) | Tests |
| F10.2 | Template state from notes, tags and the site file: declared, built, checked, in use, stale build, failed build | Tests for each state |
| F10.3 | `check-template.yaml`: linked clone to 999, checks, a `nixos-rebuild build` against the pin, clean-up even on failure, `checked=` in the notes | A throwaway template passes, and a broken one fails and leaves nothing behind. **Live** (throwaway) |
| F10.4 | `-e adopt=true`: checks VM 110 and adds its tags and notes without rebuilding it. **Live: ask first** (VM 110 is in use) | VM 110 reads as checked |
| F10.5 | Decision 13's rule in the validator, with `-e template_unchecked=true`. Merged only after F10.4 | Tests; `home` still validates |
| F10.6 | A VM tagged `nixlab-template` is never pruned or counted as a linked clone. A build refuses a VM at its ID without the tag, and replaces a failed build that has it | Tests |

### F11. ISO stages from a terminal (phase 4)

Section 3.11, "Building the ISO", without the UI (that's F17).

| Story | Change | Done when |
|---|---|---|
| F11.1 | ISOs named `nixos-installer-<template>-<store hash>.iso`, each with its `.json` file | Tests |
| F11.2 | The `iso` lock kind in `nixlab_lock.py`, exclusive and shared | Lock tests |
| F11.3 | `bootstrap.sh --iso-only` and `--upload-only` | Tests with stubs |
| F11.4 | `bootstrap.sh --from-iso`, refusing a pin mismatch, and an unknown ISO without `--allow-unknown` | Tests |
| F11.5 | The free-space checks for `build/` and `/nix` | Tests |
| F11.6 | Clean-up after each build and with `--clean`: keeps what is current, built from or in use; touches only `nixos-installer-*`; then garbage collection | Tests |

### F12. Rebuilding a template (phase 4)

Section 3.11, "Rebuilding a template".

| Story | Change | Done when |
|---|---|---|
| F12.1 | `template_build_vm_id` and `template_check_vm_id` in the defaults, with validation | Tests |
| F12.2 | The rebuild path: build into 998, check it, destroy the old template, full clone to its ID, convert, destroy 998. A failure before the destroy leaves the old template alone | A throwaway template with a throwaway linked clone is rebuilt, and the clone still boots. **Live** (throwaway) |
| F12.3 | The per-storage guard in `template.py`, listing only `tpl-<name>` VMs or those with its base disk | Tests per storage type |
| F12.4 | Rebuild VM 110 with its hosts running. **Live: ask first; no `agent-developer` host is touched** | Every `home`, `lab` and `workstation-lab` host still boots and deploys unchanged |

### F13. Second template and release support (phase 4)

Sections 3.9 and phase 4. Done when `nixos-2611` is built, checked, and a throwaway host runs it.

| Story | Change | Done when |
|---|---|---|
| F13.1 | `scripts/check-eval.sh`: evaluate a stub host of each type against a template's pin, in the Nix image or with native Nix | Runs against `nixos-2605`, with every type passing |
| F13.2 | `check-eval.sh` on the UI's Tests tab | Listed and runnable |
| F13.3 | Release fixes in the roles' Nix files, one commit per role, with `lib.versionAtLeast` and a comment. The nixos-module skill documents the pattern | `check-eval.sh` passes for every type on 26.05 and 26.11 |
| F13.4 | App settings catalogues per release, with the checker falling back to the newest catalogue | Tests |
| F13.5 | Build `nixos-2611`'s ISO on the UI machine from a terminal; time it, and measure peak use of `/nix` and the data disk. **Live: ask first** | Recorded. If the root disk is too tight, decision 17's fallback is taken first |
| F13.6 | Declare `nixos-2611` with `template-pin`, then build and check it at VM 9011. **Live: ask first** | Checked |
| F13.7 | Deploy a throwaway host from `nixos-2611`. **Live** (throwaway) | It runs 26.11, with `stateVersion` `"26.11"` |

### F14. Moving a host (phase 5)

Section 4. Done when moves and updates work on throwaway hosts, including their failures and rollbacks.

| Story | Change | Done when |
|---|---|---|
| F14.1 | `nixos_base_build_only`: the deploy renders and builds, keeps the result as a GC root and stops. `switch.yml` can switch to a given result path | Tests |
| F14.2 | The move's preflight: VM exists, MAC check, forward move, skip rule, `check-eval.sh` for the type, storage that can snapshot, thin pool space, no address change | Each refusal tested, before anything changes |
| F14.3 | Step 2: record the generation, copy `/etc/nixos` aside, write the target `nixpkgs.json`, build only; put `/etc/nixos` back on failure | Tests |
| F14.4 | Step 3: the snapshot, with `<type>_move_quiesce` for postgres, gitea, garage and nats; services started again if it fails | Tests |
| F14.5 | Step 4: switch to step 2's result, with the app settings rollback off; reboot; `after-reboot.yml` | Tests |
| F14.6 | `roles/openbao/tasks/after-reboot.yml`, which unseals | A throwaway OpenBao host is unsealed after a reboot. **Live** (throwaway) |
| F14.7 | Steps 5–6: verify, then update the tag and notes; the snapshot is kept, and the run prints how to remove it | Tests |
| F14.8 | Step 7: switch back to the recorded generation, put `/etc/nixos` back, reboot, check again | Tests, including a failure before the switch |
| F14.9 | `-e rollback_snapshot=<name>`, then rewriting the notes' `nixpkgs:` line (a rollback doesn't restore notes) and checking the tag | A throwaway host is restored. **Live** (throwaway) |
| F14.10 | Not needed: F1.5 showed that a disk grows with a snapshot present | — |
| F14.11 | `-e nixos_update=true` (a move to the same template), and `-e hosts=all` for a network | Section 10's `hosts=all` tests |
| F14.12 | `ui-host.yaml -e nixos_update=true` and `-e template_move=true`: both disks snapshotted, the UI's own checks | Works on a throwaway UI machine. **Live** (throwaway) |
| F14.13 | Phase 5's live tests: a 26.05 webserver, a postgres with a data disk, and an OpenBao, each moved to 26.11; forced failures; a snapshot rolled back. **Live** (throwaway) | Each one moves, rolls back automatically on failure, and keeps its snapshot |

### F15. UI for templates and moves (phase 6)

Section 3.8. Each story is checked in the headless browser harness.

| Story | Change | Done when |
|---|---|---|
| F15.1 | The Templates page: one card per template, with state, pin, VM state, hosts on it and hosts asking for it, and Build, Check and Rebuild per template | Server and page tests |
| F15.2 | The editor: `template` as a select on networks and an advanced field on hosts; the review lists the hosts whose template changes; **Pin current hosts** when the default changes | Tests |
| F15.3 | The host panel: release and template, "Move pending", **Move to template…** with the typed name; the `template-move` run kind under the network lock | Tests |
| F15.4 | The snapshot list with age and warning, **Remove snapshot**, **Remove snapshots older than…**, and the guarded roll-back | Tests |
| F15.5 | **Update all hosts on &lt;template&gt;**, with the order shown first | Tests |
| F15.6 | **New template…**: release list, suggested name and ID, inherited build settings, pin, evaluation check, commit | Tests |
| F15.7 | Template edits: "rebuild to apply"; `release` can't be changed | Tests |
| F15.8 | The Site settings page, with "default" or "site" on each value, and the warning when the API host or node changes; **Pin current hosts** when the default changes (moved from F15.2) | Tests |
| F15.9 | Freshness: pin age, the GitHub comparison (cached, `ahead_by`), expected end of life, the navigation badge, **Update pin…** | Section 10's freshness tests |

### F16. Rollout (phase 7)

Every story here is **Live**, and each one starts only when the user agrees.

| Story | Change | Done when |
|---|---|---|
| F16.1 | Pin `home.nats` with `nixos_update` | Pinned, checks pass, its snapshot removed after a while |
| F16.2 | Pin the other hosts of `home`, `lab` and `workstation-lab`, one at a time or a network at a time | Every host there pinned |
| F16.3 | Pin the UI machine from a workstation, after a few hosts have gone well | Pinned |
| F16.4 | Choose the hosts that move to 26.11 and their order (4.4), with the user | A list in this plan; each move is then its own run |

### F17. ISO management in the UI and pin drafts (phase 8)

After rollout. Neither is needed to run a second template.

| Story | Change | Done when |
|---|---|---|
| F17.1 | The `iso-build` and `iso-upload` run kinds, and `template-build`'s `iso` option, with operators allowed to build and upload ISOs (decision 16) | Run kind tests |
| F17.2 | The ISO list on each card with states, **Build ISO**, **Upload**, **Build template from this ISO**, delete, **Clean up** and free space | Page tests and the harness |
| F17.3 | The daily check (a timer on the UI machine, cron on a workstation) and its draft files | Section 10's pin draft tests |
| F17.4 | Drafts on the Templates page: **Review** opens **Update pin…** filled in; dismiss | Page tests and the harness |
