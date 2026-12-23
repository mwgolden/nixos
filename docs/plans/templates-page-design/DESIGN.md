# nixlab Templates page: design

Date: 2026-12-23
Status: ready to build, except the parts listed under [Not designed yet](#not-designed-yet)

The Templates page should open with what needs a decision, and keep builds and moves one click away. This document covers the new pages, the rules behind them, and the server change that per-host pins need.

The screens are in `screens/` (open `1-overview.html` in a browser) and as pictures in `images/`.

**About the numbers.** Counts and dates in the screens are sample data from the page as printed on 2026-12-23. They assume that all 17 hosts shown on `nixos-2605` take the default, and that the four `home` hosts name `nixos-2611` themselves. The real page must work these out from the live network repository.

**About the code references.** File and line references come from Matthew's review. The code wasn't read while writing this document, so check them before editing.

## Problems with the current page

- The most urgent fact, that the default template loses support in 8 days, is small amber text under a green "checked" label.
- Facts repeat. The 6,162 commits appear three times on one card, and the 10 `agent-developer` hosts are listed twice.
- Each template card has five to seven buttons of similar weight.
- Rebuild, Roll back and ISO Delete are greyed out with no reason given.
- Snapshots, prerequisites and disk space share one long page with the templates.

## Rules the design depends on

### Which template a host uses

The first of these that is set:

1. `template:` on the host
2. `template:` on its network
3. `default:` in `site/templates.yaml`

A host **takes the default** only when neither 1 nor 2 is set. Every "takes the default" count uses this rule.

### What each host can do

| Host | Can it move? | Next step |
| --- | --- | --- |
| Deployed and adopted | Yes | Move it, if it isn't on the target already |
| Deployed, no `tpl-` tag | Not yet | Deploy it on the release it runs now, which adopts it |
| Not deployed (no VM) | No | Deploy it. The first deploy clones its template |

A move upgrades an existing VM in place. The move's preflight refuses a host with no VM and changes nothing.

### What changing the default does

| Host takes the default and is | Effect of a new default |
| --- | --- |
| Deployed | Nothing moves, but its deploys stop with "this is a template move" until it is pinned or moved (`NIXOS-TEMPLATES.md:340`, section 3.6) |
| Not deployed | Its first deploy clones the new default |

Hosts that name a template, or whose network does, aren't affected.

A deployed host that isn't adopted needs the pin. Adopting is a deploy, so without the pin it can be neither adopted nor moved.

### Pins

- Pin per host, by writing `template:` on the host. Never write it on the network.
- Pin only deployed hosts that take the default. A pin on an undeployed host would make it clone the old release.
- A move changes only that host's `template:` line.
- Once a host's template is also the default, its line can be removed so that it inherits again.

Per-host pins leave the network on the default, so hosts added later get the new template.

### Retiring a template

A template can't be retired while a host that isn't created yet names it (F6.4). Hosts that only take the default don't count towards this.

### Allow destroy

It unlocks Rebuild template and Roll back. It has nothing to do with deleting an ISO.

## Pages

The page splits into four tabs. **Check again**, **New template…**, **Move hosts…** and **Build…** stay at the top of every tab, with Build as the main button.

### 1. Overview

![Overview](images/1-overview.png)

**Needs attention** comes first. For a default template near the end of support, it shows the date, the split count, and the steps in order:

> 17 hosts take the default: 10 would need a move, 7 would clone the new default when first deployed.

1. Make the new template the default. Opens page 5.
2. Adopt the deployed hosts that have no `tpl-` tag. Leave this step out when there are none.
3. Move them. Shows "Waiting for step 2" until at least one host can move.

A newer pin gets its own, quieter card. When nothing needs attention, leave the section out.

**Templates** is a table of support left, pin age, hosts and one next step per template. Each template has a panel below it with its VM, build date, pin, ISO and other actions. The panel also lists undeployed hosts that name the template, because they block retiring it.

### 2. Hosts

![Hosts](images/2-hosts.png)

One table replaces "Hosts on it", "Hosts asking for it" and "Not adopted".

- **Template** shows the template and where it comes from: "from the default", "named on the host" or "named on the network". The sample has no network-level example.
- **State** is Adopted, Not adopted or Not deployed.
- **Next step** follows the table under [What each host can do](#what-each-host-can-do).
- **Filters** are Taking the default, Not adopted, Not deployed, one per template in use, and All. Changing the filter clears the selection.
- **Buttons follow the selection.** Ticking both unadopted and undeployed hosts shows "Adopt 10 hosts…" and "Set template for 7 hosts…".

Offer Move only when a selected host has another template to move to. The sample screen doesn't check this, so it offers Move for hosts already on `nixos-2611`.

### 3. Snapshots

![Snapshots](images/3-snapshots.png)

- Each row reads as a move, such as "nixos-2605 to nixos-2611", with the generation and age in columns.
- Snapshots of the same host sit together.
- Age is in hours for the first day, then days, instead of "less than a day".
- A host that isn't in the selected release's files gets **Copy remove command**, which copies the full `qm delsnapshot` command.
- Roll back is locked while Allow destroy is off, and the page says so.

### 4. Build environment

![Build environment](images/4-build-environment.png)

Disk space, installer ISOs and prerequisites. The tab label says "ready" when every prerequisite passes and both disks have room for a build. Otherwise it should say what is wrong, such as "low space".

Prerequisites can start collapsed when all 14 pass, and should open when one fails.

An ISO that can't be deleted says why, in place of a greyed-out button. The sample says "Kept: nixos-2611 was built from it". That reason is inferred from the clean-up rule, so confirm it against the code.

### 5. Make default

![Make default](images/5-make-default.png)

Shows the effect on each group before anything is written:

| Group | What the page says |
| --- | --- |
| Deployed, takes the default | Will be pinned to the current default. Lists each host |
| Undeployed, takes the default | Will clone the new default. Not pinned |
| Names its own template | Not affected |

Pinning is preselected. Choosing "Don't pin them" warns that the hosts' deploys will stop. The main button says what it will do: "Pin 10 hosts and make default" or "Make default without pinning".

### 6 and 7. Move hosts

![Move hosts today](images/6-move-hosts-today.png)

When no host can move, the page says so and gives each group's next step.

![Move hosts once adopted](images/7-move-hosts-once-adopted.png)

When hosts can move, the page lists them with checkboxes and says what happens to each one. Hosts that can't move are listed underneath with the reason. One host is ticked to start with, to encourage a trial move. The sample ticks `agent-developer.monitoring`, which is an arbitrary choice.

## Server change: pin per host

`pin_networks` (`ui/server/site.py:143-157`) writes `network.template` on every network that has hosts taking the default, whether or not they are deployed. It needs to:

1. Write `hosts[i].template`, set to the current default, on each host that is deployed and takes the default.
2. Leave the network block alone.
3. Leave every existing `template:` line alone, on hosts and networks.
4. Tell deployed from undeployed hosts by Proxmox VM state, which the preview already has.
5. Refuse the change if that state can't be read. Treating unknown hosts as undeployed could leave a deployed host without a pin, and its deploys would stop.
6. Work the list out again when applying. If it no longer matches the preview, write nothing and show the new preview.

The preview's `pinned` list then names hosts instead of networks. It also needs the undeployed hosts that take the default, so the page can show both counts.

These describe the network-level pin today and change with it:

- `SiteSettings.tsx:145` and `SiteSettings.tsx:176`
- Section 3.9 of the plan (`NIXOS-TEMPLATES.md:536`)

## Acceptance checks

**Counts and pins**

- [ ] A host with no `template:` on itself or its network counts as taking the default. One with either doesn't.
- [ ] The count splits into deployed and undeployed hosts, and the two add up to the total.
- [ ] On a network with both, only the deployed hosts are pinned.
- [ ] No network block changes when the default changes.
- [ ] A network that already sets `template:`, and its hosts, are left as they were.
- [ ] After the change, a pinned host still deploys, and a new host on the same network resolves to the new default.
- [ ] With Proxmox unreachable, the change is refused and no file is written.
- [ ] If a host is deployed between preview and confirm, nothing is written and a new preview appears.

**Pages**

- [ ] Hosts with no VM and unadopted hosts can't be selected for a move.
- [ ] A template named by an undeployed host shows that host, and can't be retired.
- [ ] Every locked action says why beside it.
- [ ] If Proxmox or GitHub can't be read, the page says which facts are missing or old, and doesn't show a zero.
- [ ] Every action works by keyboard, and no state is shown by color alone.
- [ ] At phone width, tables scroll inside their own box and the page doesn't scroll sideways.

## Visual style

The design keeps the current look: a white page, thin borders, Noto Sans, and Noto Sans Mono for names and code.

| Use | Color |
| --- | --- |
| Text | `#16181d` |
| Secondary text | `#565d6b` |
| Lines | `#dfe2e8` |
| Main button, links | `#1f56a8` |
| Good | `#1f6b3a` |
| Warning text | `#7d4a00` |
| Warning background and border | `#fff5dc`, `#dfb65a` |

Buttons are at least 44 px high. Use one main button per section, and an ellipsis on any button that opens another step.

## Not designed yet

- The **Build…** flow
- The **Adopt hosts…** and **Set template…** steps. In the screens, Adopt hosts… links to the Hosts tab.
- Removing a host's `template:` line once it matches the default
- Progress and failure while a move or build runs. The Runs page may cover this.

## Open questions

1. Why is ISO Delete greyed out today? The "Kept" wording depends on the answer.
2. Does anything else block retiring a template, such as being the default or having deployed hosts on it? Only F6.4 is covered here.
3. The `nixlab` VM (101) was moved to `nixos-2611`, but it isn't in the selected release's files. Should it appear on the Hosts tab, or only under Snapshots as it does now?

## Suggested build order

1. The server change, with its tests. The Make default page depends on it.
2. Make default and the split count.
3. The Hosts tab, then Move hosts.
4. Overview, Snapshots and Build environment.
