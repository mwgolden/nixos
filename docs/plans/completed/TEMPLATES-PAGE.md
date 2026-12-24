# Plan: a redesigned Templates page

The Templates page (`ui/web/src/Template.tsx`, with `Snapshots.tsx`, `Isos.tsx` and `NewTemplate.tsx`) is one long page of template cards. The most urgent fact, that the default template's support ends soon, is small amber text under a green "checked" badge. Facts repeat, each card has five to seven buttons of the same weight, locked buttons don't say why, and snapshots, prerequisites and disk space share the page with the templates.

The design in [templates-page-design/DESIGN.md](templates-page-design/DESIGN.md) (screens in [templates-page-design/images/](templates-page-design/images/)) fixes this. The page opens with what needs a decision, splits into four tabs, and gets two step pages: **Make default** and **Move hosts**. It also needs one server change: changing the default pins **hosts**, not networks.

This plan builds that design **in the current UI's look**. Where the design and the current UI disagree on page width, colour, type or component styling, the current UI wins (section 2). The work is on `feature/templates-page-redesign`, and it changes only the Templates page, its two new step pages, and what the server change forces elsewhere (the wording on Site settings, 4.1).

## Progress

Done. All stories were built on 2026-12-23, and the user accepted the page in the running UI on 2026-12-24, which completed TP11 and the plan. All four decisions in [section 6](#6-decisions) were made on 2026-12-23: the recommended option (a) each time.

| Story | State | Notes |
|---|---|---|
| TP1 | Done | `SiteSettings` takes the Proxmox client (`app.py`). `default_takers` splits the hosts taking the default into deployed (a VM with the host's `vm_id` **and** name, as `move_guard` matches) and undeployed; `pin_hosts` sets `hosts[i].template` on the deployed ones only, through the editor's ops. With Proxmox unreadable, pinning is refused (409) and nothing is written; without pinning the change is allowed and `default_hosts.deployed` is `null`. The preview gives `pinned` as `network.host` IDs and `default_hosts` (`all`, `deployed`, `undeployed`, `error`). `PUT /api/site` reads Proxmox again and refuses (409, with the new `preview`) when `pinned` doesn't match the request's; `ApiError` now keeps the response body so Site settings shows that preview. Message: "keep N deployed hosts on …". Site settings' text, `ui/README.md` and a note in NIXOS-TEMPLATES.md 3.9 describe host pins. 9 new or changed tests in `test_ui_site.py` cover every "Counts and pins" check; full suite (1648) and Vitest (107) pass |
| TP2 | Done | `status()` gives `hosts` (every host in the selected release's files: `id`, `network`, `name`, `vm_id`, `template`, `source` of `host`/`network`/`default`, the template's `release`, `deployed`, `runs`) and `default_hosts` counts (`total`, `deployed`, `undeployed`, `unknown`). Worked out in `Template._hosts` from the network configs rather than a new `nc` resolver: it needs the source as well, and the files are already read there. Deployed matches `vm_id` and name, as TP1 and `move_guard` do; `deployed` is `null` and counted as unknown without Proxmox. 2 tests (each source and state, a VM with the host's ID but another name, Proxmox unreadable). `hosts_asking` stays until TP7 |
| TP3 | Done | `src/templates.ts`: `hostState`, `canMove` (with the validator's forward-only and skip-one rules, so the server also gives each host's `skip_release_check`), `moveTarget` (what its file asks for when the VM runs another, else the newest later template), `hostNextStep`, `templateNextStep`, `defaultSplit`, `retireBlockers`, `attention` with its steps (`waitingFor` names the adopt step's number), `hostFilters`/`filterHosts`, `selectionActions`, `ago`, `daysText`. `api.ts` has `TemplateHost` and the status's `hosts` and `default_hosts`. 22 Vitest tests on data shaped like the design's sample, before and after agent-developer is adopted |
| TP4 | Done | `TemplatesPage` takes the route; `templatesRoute` gives the tab and a `?query` from the hash's last part (`#/templates/hosts?filter=default`). Tabs are links (`.tabs a.tab-link`, as Admin's), so back and forward work: Overview (the cards, undeclared templates, the intro), Hosts (today's Not adopted list until TP6), Snapshots, Build environment (prerequisites, space, ISOs). Counts: hosts, snapshots (and how many are old), and `buildEnvironment`'s word (ready, low space, N missing; 1 test). Snapshots are loaded by the page (`useSnapshots`) for the count; **Check again** reloads both. Move hosts… and Build… join the head with TP7 and TP8. The design's sample data moved to `src/templates.fixture.ts`, shared by the tests and a local, untracked harness (`ui/web/.harness/`: the real App with `fetch` answered from the fixture) that draws the page headless; checked there on all four tabs |
| TP5 | Done | `MakeDefault.tsx` at `#/templates/default/<name>`, reached for now from **Make default…** on a usable, non-default card (TP8 moves it to the table and the attention card). The three groups come from the site preview's `default_hosts` (deployed, undeployed) and the status (hosts that name their own); the radios re-run the preview; the main button says what it writes. Pinning without Proxmox: the page says why and asks the preview without pinning for the diffs, so **Make default without pinning** still works. A 409 on save shows the server's new preview and the reason. After saving, `ReleaseSteps.tsx` (new, shared with TP7) makes and selects a release, each step shown first. Checked in the harness with clicks (`?click=`): both radios, the host list, the save and its release step, the 409 with a changed list, Proxmox unreadable. Admins only; others get a sentence |
| TP6 | Done | `TemplateHosts.tsx`: one table (checkbox for admins, host, VM or "None yet", template and where it comes from, or what the VM runs when its file asks for another, state badge, next step with the reason a move can't happen yet). Filters with counts from `hostFilters` (no count, `?`, for the states without Proxmox); `?filter=` in the hash picks one; changing it clears the selection; **Select these N**, **Clear selection**. Selected movable hosts give **Move N hosts to <target>…** (a link to TP7's page with `?hosts=`), one per target; not-adopted and undeployed ones get a sentence instead, linking to their network's page to deploy (decision 3: no Adopt or Set template step yet). Decision 1: `outsideHosts` lists host VMs not in the files (VM 101) under **All** only, "Not in the network files", no checkbox, "Moved from a terminal" (1 test). Unknown hosts have no checkbox. Checked in the harness at 1600px and 400px (the table scrolls in its box), adopted and not, with a full selection, and without Proxmox |
| TP7 | Done | `MoveHosts.tsx` at `#/templates/move/<target>?hosts=`, from **Move hosts…** in the head (to the newest usable template) and the Hosts tab's selection. Movable hosts (`canMove`) in two columns, **Select all N**; ticked first: `?hosts=`, else the first in the move order (decision 4: new `GET /api/templates-move-order`, `Template.move_order`, from `network_config_move_order`; 1 test). "For each host" in the real order (2). The hosts that can't move are grouped by why with their next step (not adopted, with **Adopt hosts…** to the Hosts tab's filter; no VM; already there; refused by the release rules; unknown). Decision 2(a): **Move N hosts** previews and saves `template: <target>` on the ticked hosts in one commit (new `POST /api/site/host-templates/preview` and `PUT /api/site/host-templates`, admin by their path; refused on a stale hash or problems; 4 tests), then `ReleaseSteps`, then one move at a time, each confirmed by typing its host's name; `useStartRun().start` now returns the run, which the page polls every 3 s; **Move next: …** only after a success, and a failure stops the rest with what to do. Checked in the harness through every stage with clicks and typing, success and failure. `hosts_asking` stays on the Overview cards until TP8 |
| TP8 | Done | `TemplateOverview.tsx`: **Needs attention** from `attention()` (the warn card with the split count, linked to the Hosts tab, and numbered steps: **Make default…**, **Adopt hosts…** to the not-adopted filter, **Move hosts…** or "Waiting for step N" / "Not known without Proxmox", **New template…** when nothing newer is declared), then a quieter card per pin draft (**Dismiss**, **Review pin…**); the section is gone when there's nothing. **Templates** table: state ("Checked … ago" or what it is), support left, pin age and commits behind, hosts running it and taking it as the default, one next step from `templateNextStep`, with its lock reason beside it. Below it, `TemplatePanel` per template (a `details`, open by itself when failed, not built, not ours, in error or drifted): VM, release, built and checked, pin, reasons, drift, hosts running it, undeployed hosts that name it and what else blocks retiring it (open question 2), ISOs, and the actions; **Rebuild template…** says "Turn on Allow destroy to rebuild." beside it. Decision 3(a): **Build…** (primary, in the head) opens a dialog of each template's build action, rebuild locked the same way, and Build ISO. `hosts_asking` is gone from the cards, the server and the API (the status's `hosts` covers it; its tests moved). The intro paragraph and the Not adopted list are gone (the Hosts tab has them). The tab row scrolls in its own box at phone width. Checked in the harness: sample, adopted, no Proxmox, an open panel, the dialog, 400px. Full suite (1655) and Vitest (132) pass |
| TP9 | Done | No playbook change was needed: `move-snapshot.yml` already writes "before moving X from A (r) to B (r), generation N" into the description, so `_snapshot_move` (`template.py`) reads `from`, `to` and `generation` from it, and `to` alone from the name (`nixlab-pre-<template>-<stamp>`) when there's none; `from` is "its channel" for a host that had no template (2 tests). The table: Host and VM (once per host), Move ("A to B" with the snapshot's name), Generation, Taken (`ago`: hours for the first day, then days, the old badge, the time), Actions. `groupSnapshots` keeps a host's snapshots together, oldest first (1 test). An undeclared VM gets **Copy remove command** (`qm delsnapshot <vmid> <name>`, copied exactly; shown as text if the clipboard refuses) and "Removed from a terminal", with one sentence under the table. Roll back's lock is said once above the table. Checked in the harness |
| TP10 | Done | The tab, in the design's order: **Space for a build** as a card per disk (free, what a build needs and what it leaves, or "Too little… Clean up first." with a warn border, the path); **Installer ISOs**, now every ISO in one list (by template) with **Clean up**, and a sentence for any that belong to no declared template; then **Prerequisites** in a `details`, "N of M ready", closed when all pass and open when one fails (a failed one also says "missing" to screen readers). A kept ISO says "Kept: X was built from it" where Delete was (open question 1: the rule is `built_from`), on the panels too. The tab's word comes from TP4's `buildEnvironment`. Checked in the harness: ready, and low space with a missing prerequisite |
| TP11 | Done (accepted 2026-12-24) | `ui/README.md`: the Templates page in its tabs, Make default, Move hosts, Copy remove command, the page's files; the `ui-frontend` skill: link tabs with their own route, the step page and attention classes, and a locked control saying why beside it. Checked in the local harness (`ui/web/.harness/`, untracked: `main.tsx` answers `fetch` from `templates.fixture.ts`, `?s=` picks the data, `?click=` presses buttons, `type:` types, `wait:` waits; `shoot.sh` takes the screenshot) at 1600px and 400px, as admin and as viewer (no actions, no checkboxes). The design's page checks, below. Not checked headless: keyboard focus moving through the page and the dialogs, and the page against a real server and Proxmox |

### The design's page checks

- [x] Hosts with no VM and unadopted hosts can't be selected for a move (`canMove`; the Move page lists only movable hosts; Move on the Hosts tab only for them).
- [x] A template named by an undeployed host shows that host, and can't be retired (its panel; `retireBlockers`).
- [x] Every locked action says why beside it (Rebuild, Roll back once above the table, kept ISOs, the table's next step, Make default without Proxmox, Move next while a move runs).
- [x] If Proxmox or GitHub can't be read, the page says which facts are missing or old, and doesn't show a zero (unknown states, `?` counts, "Not known without Proxmox", "GitHub read …, this is what it last knew").
- [x] No state is shown by colour alone (badges and words; prerequisites have ✓/✗ and "missing"). Every action is a button, link, checkbox, radio or `details`, so it works by keyboard; focus order wasn't checked headless.
- [x] At phone width, tables and the tab row scroll inside their own box and the page doesn't scroll sideways.

## Rules for this plan

- **Don't run anything against agent-developer** or VMs 301–310, and don't start real runs (deploy, move, build, snapshot removal, rollback) from the page to test it. Check with the unit tests, the server tests and a stand-in Proxmox, as the network map's screenshots were (NETWORK-MAP-LOOK.md, M6.3). The sample data in the design (17 hosts taking the default, 10 of them on agent-developer) is the shape to test with, not something to reproduce live.
- No new npm dependency.
- Commit and push each story, then go on to the next. Stop on an error or an open decision.

## 1. What exists

- **`GET /api/templates`** (`TemplatesService.status`, `ui/server/template.py:211`) gives one card per declared template: state, freshness (`eol_days`, `pin_age_days`, `ahead_by`, `reasons`), pin, VM, `hosts_on` (VMs with its `tpl-` tag), `hosts_asking` (hosts whose files resolve to it, with `deployed` and `runs`), drift, the pin draft and its ISOs. The page also gets `not_adopted` (host VMs without a `tpl-` tag), `undeclared`, `isos`, `space`, `prerequisites`, `busy` and `iso_busy`.
- **What a host resolves to** comes from `nc.resolved_templates` (host, then network, then `default:`), but not **where** it comes from. No response says "from the default", "named on the host" or "named on the network".
- **Moves.** `template-move` (`playbooks/move-template.yaml`) moves one host, confirmed by typing its name, and `move_guard` refuses a host whose files don't ask for another template or that has no VM. The files must ask for the new template **before** the run: the move reads the selected release. Today the only way to start one in the UI is the host panel's **Move to …** (`diagram/HostPanel.tsx:153`).
- **Changing the default** is on Admin → Site settings (`SiteSettings.tsx`). `SiteSettings.changed` with `pin_hosts` calls `pin_networks` (`ui/server/site.py:143-157`), which writes `network.template` on every network with a host taking the default, deployed or not. `SiteSettings` is built as `SiteSettings(root, networks)` (`app.py:204`) and has no Proxmox client.
- **Snapshots** (`GET /api/snapshots`): VM, host, network, `declared`, name, `taken`, `age_days`, `old`, `description`. No generation and no "from" template: the name says only the target (`nixlab-pre-<template>-<stamp>`). An undeclared VM's row already shows the `qm delsnapshot` command as text.
- **ISOs.** Delete is disabled while `iso.built_from` is non-empty, with the title "Kept: X was built from it", or while the ISO lock is held (`Isos.tsx:88`). This answers the design's open question 1: the "Kept" wording is right.
- **Retiring.** There is no retire action. The validator warns about a template no host resolves to, "it can be retired once no VM runs it" (`network_config.py:708`), and F6.4 requires that a template an uncreated host resolves to exists. This answers open question 2: besides undeployed hosts that name it, **VMs that run it** and **being the default** also block retiring it (a default is resolved to by every host taking the default).

## 2. The current look wins

The design was drawn on a white page in Noto Sans. The UI is dark only, in `system-ui`, with tokens in `styles.css` (ui-frontend skill). So:

| Design says | We use |
|---|---|
| White page, `#16181d` text, `#565d6b` secondary, `#dfe2e8` lines | `--bg`, `--surface`, `--text`, `--muted`, `--border` |
| Main button and links `#1f56a8` | `button.primary` and links, on `--accent` |
| Good `#1f6b3a` | `--ok` |
| Warning `#7d4a00` on `#fff5dc`, border `#dfb65a` | `--warn` on `--warn-bg`, the border of `.notice.warn` |
| Noto Sans, Noto Sans Mono | `system-ui`; `<code>` and `--mono` for names, VM IDs, revisions and file names |
| Page about 1720px wide in the pictures | `.shell`, 1600px, as every page. The step pages keep their prose to `.lede`'s 70ch but use the page's width |
| Buttons at least 44px high | the current button sizes. Checkboxes and tabs get a larger hit area (label padding), not a new button size |
| Locked buttons with a dashed outline | the current disabled style, with the reason as `.muted.small` text beside the button, and as its `title` |
| Its own tab strip | `.tabs` with `button[aria-selected]`, the count in `.muted` after the label |
| Status words in colour ("Not adopted" in amber) | the same words, in `.badge.warn` etc., so they don't read by colour alone |

New tokens aren't needed. New classes go under `/* Templates */` in `styles.css` (the attention card with numbered steps, the template table's panels, the filter row).

The design keeps these rules, which do apply: one main button per section; an ellipsis on a button that opens another step; every locked action says why beside it; tables scroll in `.table-wrap` at phone width.

**One correction to the design.** Its Move hosts page lists, for each host, "checks, snapshots, upgrades, then updates the host's `template:` line". In this codebase the line changes first (a saved commit and a selected release), and then the run checks, snapshots and upgrades. The page says it in that order.

## 3. Rules the page works out

From DESIGN.md, "Rules the design depends on". They go in a pure module, **`ui/web/src/templates.ts`**, with Vitest tests (`templates.test.ts`), so the page, the counts and the step pages agree:

- **Source:** a host's template comes from the host, its network, or the default; it **takes the default** only when neither of the first two is set.
- **State:** Adopted (VM with a `tpl-` tag), Not adopted (VM, no tag), Not deployed (no VM), or Unknown (Proxmox couldn't be read). Unknown is never counted as either side, and the page says the count is incomplete instead of showing a zero.
- **Can move:** deployed and adopted, its VM runs another template than the target, and the target is a forward move the validator allows (no older release; at most one release skipped unless `skip_release_check`). Otherwise the reason: "No VM yet: its first deploy clones …", "Not adopted: deploy it on the release it runs now", "Already on …", "… is older than what it runs".
- **Next step** per host and per template (the tables in DESIGN.md).
- **Attention:** a template within 60 days of the end of support (the threshold the cards use today) that any host runs or resolves to. If it is the default, the steps are Make default → Adopt (only when deployed default-takers aren't adopted) → Move ("Waiting for step 2" until one can move). If it isn't, there is no step 1. This generalises the design's card so that the hosts pinned by step 1 still show as needing a move afterwards.
- **Ages:** "N hours ago" for the first day, then days; dates in the browser's locale, as today.

## 4. Server

### 4.1 Pin per host (DESIGN.md, "Server change")

`pin_networks` becomes `pin_hosts(template, vms)`:

1. Sets `hosts[i].template: <old default>` on each host that is **deployed** and takes the default, using the editor's ops, so comments and order stay.
2. Leaves every network block alone, and every existing `template:` line.
3. Tells deployed from undeployed by the host's `vm_id` in Proxmox's VM list. `SiteSettings` gets the Proxmox client (`app.py:204`).
4. Refuses the change, writing nothing, if Proxmox can't be read and any host takes the default.
5. On save, works the list out again. The save request carries the preview's `pinned` list; if it no longer matches, nothing is written, and the response (409) carries the new preview.

The preview's `pinned` becomes a list of `network.host` IDs, and the preview adds `unpinned`: the undeployed hosts taking the default, which will clone the new default. The commit message says "keep N hosts on <old default>".

Forced changes outside the Templates page: the **Pin current hosts** text on Site settings (`SiteSettings.tsx:145`, and the review line at `:176`) describes host pins; and section 3.9 of `completed/NIXOS-TEMPLATES.md` (`:536`) gets a note that the network-level pin was replaced, pointing here.

### 4.2 Hosts and their templates

`status()` adds **`hosts`**: one entry per host in the selected release's files, `{id, network, name, vm_id, template, source: "host" | "network" | "default", deployed: bool | null, runs: <tpl- tag> | null, release}`, and the default's split, `default_hosts: {total, deployed, undeployed, unknown}`. `nc` gets a variant of `resolved_templates` that also returns the source. The per-card `hosts_asking` stays until the page no longer uses it, then goes (TP7).

Host VMs that aren't in the files (the UI machine, VM 101) stay in `hosts_on` and `not_adopted` as today; where the Hosts tab shows them is decision 1.

### 4.3 Snapshots

Each snapshot gets `to` (from its name), and `from` and `generation` where the move's description records them, else `null`. If the move playbook doesn't write them into the description yet, it starts to, and older snapshots show "—". Read `move-template.yaml` before choosing.

## 5. Pages

Routes (and the comment above `useRoute` in `App.tsx`):

| Route | Page |
|---|---|
| `#/templates` | Overview |
| `#/templates/hosts` | Hosts, with `?filter=` in the hash for the links from Overview ("17 hosts", "Adopt hosts…") |
| `#/templates/snapshots` | Snapshots |
| `#/templates/build` | Build environment |
| `#/templates/default/<name>` | Make default |
| `#/templates/move/<name>` | Move hosts |

The page head (**Check again**, **New template…**, **Move hosts…**, **Build…** as `primary`) is on every tab; New template, Move and Build are for admins only, as today. The tabs show their counts: Hosts N, Snapshots N (with "old" when any is), Build environment "ready" or what is wrong ("low space", "2 missing").

- **Overview** (picture 1). *Needs attention* (3), then the pin-draft card when there is one (the current `PinDraftNote`, as a quieter card with **Dismiss** and **Review pin…**), then *Templates*: a table with Template (name, `default` badge, state when not "checked"), Support left, Pin (age, commits behind, linked to the compare URL), Hosts ("4 running it", or "None confirmed" with "17 take it as the default") and one next-step button. Under the table, one `details` per template ("<name> details and actions"): VM, built and checked, pin, ISOs, drift, the undeployed hosts that name it and the VMs that run it (the blockers for retiring, 1), and the actions: Check template, Build ISO, Update pin…, Edit settings…, Update hosts on …, Rebuild template… (locked, "Turn on Allow destroy to rebuild."). A failed or unbuilt template's panel opens by itself.
- **Hosts** (picture 2). One table replaces "Hosts on it", "Hosts asking for it" and "Not adopted": checkbox, Host, VM, Template and its source, State, Next step. Filters: Taking the default, Not adopted, Not deployed, one per template in use, All; changing the filter clears the selection; "Select these N". The buttons follow the selection: **Move N hosts…** only when a selected host can move to another template (fixing the sample, which offers it for hosts already there), **Adopt N hosts…** as a link to the not-adopted filter until designed (decision 3). Unknown states, without Proxmox, show "Unknown" and no checkbox.
- **Snapshots** (picture 3). The current section as a table: Host (and VM), Move ("nixos-2605 to nixos-2611", or "to nixos-2611" without `from`) with the snapshot's name under it, Generation, Taken (age and time). Rows of one host together, newest move last. An undeclared VM gets **Copy remove command** (the full `qm delsnapshot <vmid> <name>`, with a `.muted` "Removed from a terminal"). Roll back… stays `danger` and locked by Allow destroy, and the page says so once above the table instead of on each row. **Read again** and **Remove snapshots older than…** stay.
- **Build environment** (picture 4). Disk space, the ISO section (`IsoSection`, `IsoList`) and the prerequisites. Prerequisites start in a closed `details` when all pass and open when one fails. Delete on a kept ISO is replaced by its reason, "Kept: nixos-2611 was built from it.", in text (1).
- **Make default** (picture 5). Opened from Overview's step 1 and the table's **Make default…**. Three groups from the site preview (4.1): deployed default-takers (warn box, the radio **Pin each host to <old>** preselected or **Don't pin them**, which warns that their deploys stop; the hosts in a `details`), undeployed default-takers ("will clone <new>", "Nothing to do"), hosts that name their own ("Not affected"). The main button says what it does: "Pin 10 hosts and make default" or "Make default without pinning". It saves through `PUT /api/site` like Site settings, shows the diffs it wrote, and offers to make and select a release (the Releases page's preview, `ReleasePreviewView`). If the save gets 409 (4.1, 5), it shows the new preview and says why.
- **Move hosts** (pictures 6 and 7). With nothing movable: a sentence and each group's next step. With hosts that can move: checkboxes in two columns, **Select all N**, one host ticked to start (decision 4), "For each host" in the real order (2), and the hosts that can't move underneath with their reason. Confirming does decision 2's flow.

Every page handles loading, error (which facts are missing: "Proxmox can't be read, so which hosts are deployed isn't known"; "GitHub wasn't read today, so commits behind is from <date>"), empty (no templates declared: today's sentence) and data. Viewers see no checkboxes or actions.

## 6. Decisions

Decided 2026-12-23: option (a) for each, as recommended. The other options are kept for the record.

1. **The UI machine (VM 101) and other host VMs not in the network files** (DESIGN.md, open question 3). (a) On Hosts under **All** only, Template from its tag, State "Not in the network files", no checkbox, next step "Moved from a terminal"; Snapshots as now. (b) Only on Snapshots and in a template's panel, as now.
2. **What Move hosts does on confirm.** The files must change before a run, and the follow-up plan's rule is one host per run, checked before the next. (a) One commit sets `template: <target>` on the ticked hosts, then make and select a release, then the page starts **one** move, confirmed by typing that host's name as today; when it succeeds the page offers **Move next: <host>…**. Hosts whose line changed but haven't moved yet are listed, since their deploys stop until they move. (b) The same, but the page starts each run in turn on its own and stops at the first failure: less clicking, but the queue is lost if the tab closes, and it needs a batch confirmation the server doesn't accept today. (c) Change the line, release and move one host at a time, a release per host.
3. **The parts the design leaves out** (Build…, Adopt hosts…, Set template…). (a) **Build…** opens a small dialog listing the templates with each one's build action as it is today (Build template / Build again / Build ISO / Rebuild template…, with its lock); **Adopt hosts…** links to Hosts with the Not adopted filter, as in the screens; **Set template…** isn't shown until it's designed. (b) Leave Build… out of the head until it's designed, too.
4. **Which host is ticked first on Move hosts.** The design's choice was arbitrary. (a) The first host in the move order the UI already suggests for a network (hosts nothing depends on first, the router last); (b) none ticked; (c) the first in the list.

## 7. Stories

In the design's build order: the server change first, since Make default depends on it.

| Story | Change | Done when |
|---|---|---|
| TP1 | **Pin per host** (4.1): `pin_hosts`, Proxmox in `SiteSettings`, `pinned` as host IDs, `unpinned`, the refusal without Proxmox, the recheck on save with 409 and the new preview; the commit message. The Site settings wording and the note in NIXOS-TEMPLATES.md 3.9 | Tests in `tests/test_ui_site*.py` for each acceptance check under "Counts and pins" in DESIGN.md: the split adds up, only deployed hosts on a mixed network are pinned, no network block changes, a network or host that names a template is left alone, a pinned host still resolves to the old default and a new host to the new one, Proxmox unreachable refuses and writes nothing, a host deployed between preview and save gives 409 and writes nothing. Full suite passes |
| TP2 | **Hosts in the status** (4.2): `hosts` with `source`, `default_hosts`, `nc`'s resolver with sources | Server tests: each source, each state, Unknown without Proxmox, the split |
| TP3 | **`templates.ts`** (3): source, state, can-move and its reasons, next steps, attention and its steps, ages; the `api.ts` types | Vitest tests for each rule, including a forward-only refusal, Unknown never counted, the attention card with and without step 2 and for a non-default template |
| TP4 | **The tabs and routes** (5): the page head, `.tabs`, the routes, the tab counts; Overview, Snapshots and Build environment as tabs holding today's sections unchanged for now | Each route opens its tab, back and forward work, the counts are right on stand-in data |
| TP5 | **Make default** (5) | On stand-in data shaped like the design's sample: the three groups and counts, both radios and their buttons, the save's diffs, the 409 path, the release offer. No real save to the live repository |
| TP6 | **Hosts tab** (5), with decision 1 | Filters, select-these, the selection's buttons (Move only when a selected host can move), no checkbox for Unknown or viewers; 400px wide scrolls in the table |
| TP7 | **Move hosts** (5), with decisions 2 and 4; `hosts_asking` and `not_adopted` dropped from the page and, if unused, the server | Nothing-movable and movable states on stand-in data; the commit and release steps shown before they're taken; non-movable hosts with reasons; no run started in testing |
| TP8 | **Overview** (5): Needs attention, the pin-draft card, the templates table, the details panels with the retire blockers and the locked actions' reasons; decision 3's Build… | Stand-in data: near end of support as default and not, nothing needing attention (the section is gone), a failed template's panel open, Allow destroy on and off |
| TP9 | **Snapshots** (4.3, 5): `from`, `to`, generation; the table, grouping, ages, Copy remove command, the one lock sentence | Server tests for the parsed fields; the copied command is exact; rows grouped |
| TP10 | **Build environment** (5): the tab's state word, prerequisites collapsed or open, kept ISOs' reasons in text | Each state word on stand-in data; a failing prerequisite opens the list |
| TP11 | **Docs and check**: `ui/README.md`'s Templates section, the ui-frontend skill if a new component class is worth reusing; the page checked headless at 1600px and 400px, every action by keyboard, no state by colour alone; the design's "Pages" acceptance checks ticked here | The user reviews the page in the running UI |

## 8. Not in this plan

- Removing a host's `template:` line once it matches the default (DESIGN.md, "Not designed yet").
- Progress and failure of a running move or build beyond what the run console shows.
- A retire action. The panel shows what blocks retiring; retiring stays the follow-up plan's story R.
- Moving agent-developer (NIXOS-TEMPLATES-FOLLOW-UP.md, A), which the user runs.
