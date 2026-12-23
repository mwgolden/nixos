# Web UI

A web front end over this repository. The plans it was built from, step by step, are [docs/plans/completed/WEB-UI.md](../docs/plans/completed/WEB-UI.md) and, for the topology, panel, drawers and Admin page, [docs/plans/completed/UI-IMPROVEMENTS.md](../docs/plans/completed/UI-IMPROVEMENTS.md).

It:

- lists the network files and checks them, with the same code as `playbooks/validate-network.yaml`. They're read from `networks/`, or from `$NIXLAB_NETWORKS_DIR` when it's set (see [networks/README.md](../networks/README.md)); the page says which. Runs started here read that folder too, unless it's a git repository of its own: then they read the selected release (see [Releases](#releases)).
- shows each network's topology, with which hosts are deployed and running, and lets you configure hosts and add VMs and services on it (see [Topology](#topology)). Its own call to Proxmox only reads the node's VM list, with the playbooks' settings (`site/proxmox.yaml` beside the network files, with `proxmox/defaults.yaml`, and `PROXMOX_TOKEN_SECRET` from the environment or `proxmox/.env`).
- runs the playbooks: validate, verify, deploy a network or a host, destroy a host or a network (only while the **Allow destroy** switch at the top right is on, and you type the name to confirm; the switch is off on every page load, turns off again once a destroy starts or after 10 minutes without a click or key press, and gates rebuilding the template too), and redraw diagrams. Each run opens in the run console at the bottom of the page (see [Runs](#runs)), and can be stopped.
- edits network files: forms for the network and each host (its type's settings come from [networks/schema/](../networks/schema/), each with its help in an (i) tooltip and a reset arrow back to the default), or the raw YAML, checked as you type, with undo and redo, and a review of the diff, the hosts it changes and the commit it makes before saving. Comments and layout are kept, and only the edited lines change. A file with errors can't be saved, nor one changed on disk since you opened it, nor one whose network a run is using. When the network folder is a git repository of its own, each save commits that file alone, with a message saying which hosts were added, removed or changed; the author is the repository's git identity (or `nixlab web UI` when it has none). With a remote, each commit is pushed, and a push that fails (the remote is down, say) waits until the next sync. Opening the editor, and **Sync** on the Networks page, fetch and fast-forward when only the remote has new commits. When both this copy and the remote have commits the other doesn't, nothing is merged: the page lists each side's, to sort out with git. A sync also warns when an `http(s)` remote can be read without logging in, since network files show your addresses, port forwards and users.
- makes and deletes networks, on the Networks page:
  - **New network…** (operators) asks for a name and a type and suggests the rest: a free bridge, a subnet in an unused `10.N.0.0/16`, the DHCP range, and for an isolated network its router's VM ID and a free WAN address on the upstream network. It's checked as you type, then written (with the router) and committed. Nothing is deployed.
  - **Delete…** (admins, with **Allow destroy** on, the typed name and a fresh code) destroys the network's VMs first, with the `destroy-network` run in the console, and deletes its file and layout once that succeeds, committing that. With no VMs it deletes the file at once. It's refused for a network with core hosts, one another network uses as upstream, while a run uses it, or when Proxmox can't be read. `secrets/<network>/` stays.
- gets SSH certificates from an OpenBao SSH user CA, as downloads (see [SSH certificates](#ssh-certificates)).
- shows every NixOS template the selected release's `site/templates.yaml` declares, on the **Templates** page: each one's state (not built, not checked, checked, older pin, and so on), pin, VM, the hosts that run it (their `tpl-` tags) and the hosts whose files ask for it, with any move pending; plus hosts not adopted yet, the installer ISOs and `bootstrap.sh --check`'s results. Each card also says how current the template is: its pin's age, how many commits its branch has had since (from GitHub's public compare API, cached for a day in `ui-state/freshness.json`, with a link to the comparison), and when its release's support is expected to end. It needs attention when the pin has been behind for more than 14 days, when the end is within 60 days or past (naming a newer template if there is one), or when a host on it isn't on its pin. The reasons are listed on the card, and **Templates** in the navigation shows how many templates need attention. If GitHub can't be reached, the card shows what it last knew and when. **Update pin…** (admin) pins the head of the template's branch (`scripts/template-pin`, which needs Nix and can take a minute) and shows the old and new revisions, their dates and the compare link. **Save pin** commits it to the branch's `site/templates.yaml`. Hosts are unchanged: after a release, **Update hosts on &lt;template&gt;…** updates them, and rebuilding the template is optional. A daily check prepares the same update as a draft: on the UI machine the `nixlab-pin-check` timer (start it now with `systemctl start nixlab-pin-check`; `journalctl -u nixlab-pin-check` says what it did), on a workstation `scripts/pin-check` from cron. For each template it asks GitHub for the comparison afresh and, when the pin is behind, pins the branch's head and writes `<template>.json` (`{template, from, to, compare_url, found}`) to `$NIXLAB_PIN_DRAFTS` (`/var/lib/nixlab/pin-drafts` on the UI machine), else `ui-state/pin-drafts/`. It never commits, releases or deploys. A newer check replaces the draft; when the head hasn't moved, the draft is kept without asking Nix again. A draft goes when the branch has nothing newer, when its template is gone, or when its `from` is no longer the template's pin (it was updated another way). When GitHub can't be read the draft is kept, and the check exits 1. The template's card shows its draft: the new revision and date, the commits since the pin and when the check found it. **Review pin…** (admin) opens **Update pin…** filled in from it, without asking Nix again, or **Pin the head now instead**. **Save pin** goes through the usual checks and commit. Saving any pin for the template, or **Dismiss** (admin), removes the draft; the next daily check drafts it again while the pin is still behind. The Admin page's **Site settings** tab (admin) is the network repository branch's `site/proxmox.yaml` as a form from its schema. Each value is marked **site** (set in the file) or **default** (`proxmox/defaults.yaml`, shown in the empty field). The tab also picks the default template from `site/templates.yaml`. **Review changes…** shows the diffs, every network file's checks with the new settings, and a warning when the Proxmox API host or node changes, since deploys and this UI's own view of Proxmox follow it once a release with the change is selected. It also lists the hosts a new default template would move. **Pin current hosts** (on by default) keeps them where they are: it sets `template:` to the old default on each network file that doesn't name its own. Saving writes and commits all of it in one commit. An admin declares a new template with **New template…**: a NixOS release branch from those GitHub lists (marked when the code has been checked on that release, or a template has it already), a name (suggested `nixos-YYMM`), a VM ID (the next free one in 9000–9099) and any build settings of its own (empty ones show what they inherit). **Pin and check** runs `scripts/template-declare.sh`, which pins the branch's head (`scripts/template-pin`) and evaluates every host type against it with a draft of `site/` (`scripts/check-eval.sh --site`). Then **Save template** writes it into the branch's `site/templates.yaml`, keeping its comments, checks every network file with it, and commits it. Host types that don't evaluate are listed; the template can still be declared. Drafts are kept in `ui-state/template-drafts/` until saved or discarded. The template is then declared but not built: make and select a release, then **Build template** on its card. **Edit settings…** on a card changes a template's build settings (cores, memory, CPU type, disk size and storage) in the branch's `site/templates.yaml`, checked with every network file and committed. They apply to its next build only: when the file and the template VM's own configuration differ, the card says **Rebuild to apply** and lists them. A template's `release` can't be changed: a new release is a new template, since hosts and their `stateVersion` refer to it, and the checks with Proxmox refuse a template whose release isn't what its VM was built with. Its VM ID, VM name and pin aren't changed there either. Each card offers admins **Update hosts on &lt;template&gt;…**: it shows first, network by network, which hosts are behind the template's pin and the order they'd be updated in (dependents first, the router last), then, with the template's name typed and a fresh code, starts one `move-template.yaml -e host=all -e nixos_update=true -e update_template=<template>` run per network. Each host gets its own snapshot, checks and rollback, and a network's run stops at its first failure. A network where some host on the template is asked to move to another release isn't updated. The page also lists every move's snapshot (`nixlab-pre-*`) on the project's VMs, oldest first, with its age, marked **old** after 14 days, since on LVM-thin a snapshot takes more of the pool as the VM writes. An admin can **Remove** one, or **Remove snapshots older than…** a number of days (the list is shown first; one `remove-snapshots.yaml` run per network), and **Roll back…** a host to one (`move-template.yaml -e rollback_snapshot=`), which throws away everything the VM wrote since: it needs **Allow destroy**, the host's name typed and a fresh code, and is checked against the VM's snapshots first. Only hosts in the selected release's files have these actions; for any other VM (the UI machine's own snapshots, say) the page gives the `qm delsnapshot` command. Each host's panel beside the topology says which NixOS release and template its VM runs. When its saved file asks for another template, it says "Move pending", and an admin can **Move to &lt;template&gt;…**: type the host's name and a fresh code, and `move-template.yaml` runs with the selected release's files, under the network's lock. It's refused while that release still has the host on the template it runs. It builds a template (`./bootstrap.sh --template <name>`), checks one (`check-template.yaml`, with `adopt` for a template that has no build record), and rebuilds one (`--rebuild`: built and checked at the scratch ID before it replaces the template, so a failure leaves the old one). On storage that records a linked clone's parent (not LVM-thin), a rebuild is refused while VMs use the template's base disk. Each card lists its template's installer ISOs, from `build/` and from Proxmox's ISO storage, each with its state: **current** (its record, `build/<iso>.json`, holds the template's pin), **stale** (an older pin, or a template no longer declared) or **unknown** (no record), and **on Proxmox** once uploaded. Operators get **Build ISO**, **Upload** and **Delete** (refused for the ISO a template VM's notes say it was built from); admins also **Build template from this ISO**, or for a template that exists **Rebuild template from this ISO…**, offered only for a current one. Below the cards, the free space in `build/` and the Nix store against what a build needs (`iso_build_min_free_gb`, `nix_build_min_free_gb`), **Clean up** (`./bootstrap.sh --clean`: for each template it keeps the newest current ISO and the one its VM was built from, removes every other `nixos-installer-*.iso` from `build/` and Proxmox, then the Nix store's garbage older than 14 days), and the ISOs that belong to no declared template. A delete is `proxmox/clean-isos.yaml -e iso_remove=<name>`. The ISO stages are runs of their own: `iso-build` builds a template's installer ISO into `build/` (`./bootstrap.sh --template <name> --iso-only`, under the ISO lock alone, so it can run while networks deploy), and `iso-upload` copies one to Proxmox (`--upload-only build/<iso>`). Neither touches a VM, so operators may run them. A template build can take an ISO from `build/` instead of building one (`--from-iso`). It's refused unless the ISO's record (`build/<iso>.json`) holds the template's pin; an ISO without a record can only be used from a terminal, with `--allow-unknown`.

**Theme**, in the header beside the user menu, picks **System** (the default: it follows the operating system's light or dark setting, and changes with it), **Light** or **Dark**. The choice is kept per browser (`nixlab.theme` in local storage). A script in `index.html` applies it before the page is drawn, so it doesn't flash the wrong mode.

## Topology

A network's page has three tabs below its actions: **Topology**, **Hosts and connections** (the host table, where clicking a row opens that host's panel under it, like an accordion, and the traffic its file allows or blocks) and **Recent runs**. The file itself is in **Edit**. The topology draws its VMs as a network map in a fixed layout (`ui/web/src/diagram/`; the design is [docs/plans/NETWORK-MAP-LOOK.md](../docs/plans/NETWORK-MAP-LOOK.md)): the upstream network as a cloud, the router, then the LAN and DMZ with their hosts. Zoom and pan with the wheel, a drag or the buttons, and **Fit** shows it all; arrow keys, `+`, `-` and `0` do the same when it has focus. A minimap appears once part of it is off screen. Hovering a host highlights its connections; `/` searches the hosts; **Last deploy** colours them by their last deploy from the UI.

- **Colour means zone**: the home or upstream network green, the LAN blue, the DMZ amber, the VPN purple, the router and CA grey. A group's border and title, a card's left edge, its icon and its cables are in its zone's colour. What an edge is shows in its line, not its colour: a network link is a solid trace, allowed traffic a thin line with an arrow, blocked traffic dotted with a cross, a `uses:` entry dash-dot, the VPN dotted. A host's state is its dot: green running, an amber square stopped, a dashed ring not deployed. The map has its own palette for each mode, and `npm run build` checks its contrast.
- **Cards** show the host's icon (its software's logo, or a glyph), name and type, state and VM ID, then its address. **Detail** changes with the zoom: zoomed out, cards show only that header line; in between, the address and ports; zoomed in, the full name in DNS, a **SERVICES** tile for each proxy route, port forward and DMZ access that reaches it, and **HARDWARE**, its size as the file sets it ("template size" where it keeps its template's). **Detail** in the controls locks it to **Compact** or **Full**, or leaves it on **Auto**.
- **Cables** run as traces from jacks on the cards: the router's WAN, LAN and DMZ interfaces (`ens18`, `ens19`, `ens20`), a bus in each group, and a drop to each host's `ens18`. Traffic between the upstream network and the LAN or DMZ is drawn through the router. Labels sit on the traces; a flow's label shows when you hover it or one of its hosts. Zoomed out, flows of one kind between the same two hosts are drawn as one, labelled with how many.
- **Panels** on the canvas: the network's name and kind at the top left; **Networks** at the top right, each zone with its CIDR, bridge, gateway and DHCP; and the **Legend** under it, with every line style and state on the map. The legend folds to a button, and the browser remembers which.

- **Selecting a host** (a click, or Enter) opens a panel beside the diagram: its state and **Deploy host**, then five tabs. **Host settings** has its settings as a form and the traffic that involves it. **Application settings** has its application settings. **Dependencies** has what it uses, what uses it and what's suggested, with a count when something needs a look. **YAML** has its entry in the network file as text, comments included, to edit and **Apply** to the draft. Nothing else in the file changes (the server cuts the entry out and puts it back, `editor.hosts_yaml` and the `yaml` change). **History** has its runs and the commits that changed it. The whole file is still edited on the editor page. Right-click or Shift+F10 opens the same actions as a menu, with **Destroy host** for admins.
- **Application settings** ([networks/README.md](../networks/README.md#application-settings)), for types that take them, are listed in the panel and in each host's card in the editor: added with suggestions from the application's known keys, changed, removed, or edited as YAML, with the keys the role sets shown read-only and what to use instead. They join the draft with the network file's edits, and a save commits both. A host whose saved application settings its last deploy from the UI didn't install is marked **not applied** on the diagram; the panel shows what that deploy changed, and the run console shows each deploy's changes. Viewers see them and change nothing.
- **Edits** from the panel, and from the editor page, go to a draft of the file shown above the diagram, with **Undo**, **Redo** (Ctrl+Z, Ctrl+Shift+Z) and **Discard**. While there is one, the diagram draws the draft as the playbooks would see it, marking unsaved and edited hosts.
- **Adding**: operators drag a host type or a service (web route, port forward, DMZ access, upstream access, dependency) from the palette onto the LAN, the DMZ or a host, or use its **Add…** button. Targets that can't take it are dimmed, with the reason; a dialog then asks for the name, VM ID, address (a free one is suggested) and the rest.
- **Dependencies** ([networks/README.md](../networks/README.md#dependencies)): the panel lists what the host **uses** and what it's **used by**: its `uses:` entries, with what opens each one, and the relationships the files already imply, such as its router or a proxy route. **Add use…** (or the palette's dependency, dropped on the host that uses another) adds a `uses:` entry, and offers the `reach:` entry its router needs. A use nothing opens yet is marked **not opened**, with a button to add the `reach:` entry. The host gets a **won't deploy** badge, and its **Deploy host**, and the network's **Deploy network**, are disabled until it's fixed. **Suggested** lists relationships found in its settings that nothing declares, with the evidence: **Declare** adds the `uses:` entry, and **Ignore…** adds a `uses_ignore` entry with an optional reason. Ignored ones are listed folded, each with **Stop ignoring**. The topology header counts open suggestions. `uses:` edges are drawn dash-dot, and **Uses** in the diagram's controls hides them. Destroying a host lists the hosts that use it.
- **Review and save…** shows the hosts the draft adds, removes or changes, those whose application settings change, its checks, a diff per file and the commit message. A removed host's application settings file is moved to a host the draft adds, or deleted, there. When deploys use releases, a deploy from there goes save, make a release, select it (with the Releases page's checks), deploy, showing each step. Deploying while there are unsaved edits opens it first.
- **Moving hosts**: operators drag hosts to other places. Where they were left is kept in `<network>.layout.json` beside the network file, committed like a save, so every browser draws the same; **Re-layout** puts them back.

## SSH certificates

The **SSH certificates** page does what `scripts/ssh-cert` does, through OpenBao's HTTP API, so it needs no `bao` CLI. Pick the CA (an `openbao` host with `ssh_user_ca: true`), log in with your OpenBao login, password and TOTP code if MFA is on for you, pick roles and a lifetime, and give your public key: paste it or choose your `.pub` file. Each certificate comes back as a download, `<role>-cert.pub`, to move into `~/.ssh/nixlab/` on the machine you SSH from; the page shows the command.

Nothing is written where the app runs, which needn't be the machine you SSH from. A certificate isn't secret, and your private key never leaves your machine. The password and code go only to OpenBao, over HTTPS checked against `secrets/<network>/<host>-tls.crt`. They aren't stored or logged, and the token they get is revoked before the page gets its answer. Plain-HTTP CAs are refused.

The page also shows the `~/.ssh/config` blocks and `known_hosts` lines that `scripts/ssh-cert --config` and `--trust-hosts` print, for your key's path, with copy buttons.

## OpenBao

The header shows each OpenBao's state (active, sealed, not initialized, unreachable), from its `/v1/sys/health`, which needs no token, read every 30 seconds. Deploys need it active ([HOME-CORE.md](../docs/plans/HOME-CORE.md), section 5). An OpenBao on an isolated network is behind its router, which this machine doesn't reach directly, so it isn't checked. When one is sealed (after a reboot or a power cut), admins get an **Unseal** button there: with a fresh code from their authenticator app, the server gives it the keys from its `secrets/<network>/<host>-init.json`, one at a time until it's unsealed. The keys never reach the browser.

## Secrets

The **Secrets** tab of the Admin page (`#/admin/secrets`), for admins, lists every host whose type has secrets (`roles/<type>/secrets.yaml`) or that has some. It shows where each host's secrets live, the same place its deploy reads them from: OpenBao once the network's OpenBao has been deployed, and `secrets/<network>/<host>.env` otherwise. It also shows which keys are set. The list never holds a value. **Show…** opens a host's values, and saving changes the ones you edited. Both ask for a fresh code from your authenticator app, good for five minutes. Changes go to OpenBao as a new version, and to the `.env` file as well when there is one, so the next deploy doesn't stop on a difference. The host uses them from its next deploy. Each showing and change is logged in `ui-state/secrets.log`, with the account and the key names, never the values. A deploy makes the keys a host is missing ([secrets/README.md](../secrets/README.md)). An OpenBao on an isolated network is behind its router, which the UI doesn't reach, so its secrets can't be changed here.

**Download backup…** on the same page gives an admin one `.tar.gz` of everything the UI machine holds that can't be made again (ui/server/backup.py):
- every network's `secrets/`, with OpenBao's init files (unseal keys, root token) and the snapshots in `secrets/<network>/backups/`. Those are only the ones `openbao-backup.yaml` made on the UI machine: migration leaves older ones on the workstation;
- `proxmox/.env` and the key files it names;
- the UI's accounts;
- each host's secrets as OpenBao holds them, for the OpenBaos the UI machine reaches.

A `README.txt` inside says what was left out, such as an OpenBao behind an isolated network's router. Downloading asks for a fresh code and is logged. The archive isn't encrypted, so keep it as carefully as the secrets in it, somewhere that is neither the UI machine nor OpenBao (HOME-CORE.md 4.4).

## Accounts

The UI's accounts are its own: not OpenBao logins and not in git ([docs/plans/HOME-CORE.md](../docs/plans/HOME-CORE.md), 2.2). They're kept in `ui-state/users.json` (or `$NIXLAB_UI_USERS`), readable only by its owner, with scrypt password hashes and TOTP secrets. There is no sign-up page; on the machine the UI runs on:

```bash
./ui.sh user add <name> [--role admin|operator|viewer]   # asks for a password, then enrols an authenticator app
./ui.sh user reset <name> [--password-only | --totp-only]
./ui.sh user list
./ui.sh user remove <name>
```

Each account has a role, checked by the server on every request:

| Role | May |
|---|---|
| viewer | read every page; check and preview edits in the editor; get SSH certificates (OpenBao decides which) |
| operator | also save network files, sync, make and select releases, run the validate and verify playbooks, deploy, redraw diagrams, build installer ISOs, upload them to Proxmox, delete them and clean them up, cancel runs |
| admin | also destroy hosts and networks, build (also from an ISO in `build/`), check and rebuild templates, move hosts to another template, remove move snapshots and roll back to them, unseal OpenBao, see and change hosts' secrets, and manage accounts |

The page doesn't offer what a role can't do, and the server refuses it anyway. Destroying a host or a network, and rebuilding a template (not its first build), need the typed name and the **Allow destroy** switch. The code given at login counts for the whole session, so these, and the other actions this README says ask for a fresh code (unsealing, secrets, accounts, the remote), don't ask again. To ask again instead, set `LOGIN_STEPS_UP = False` in `ui/server/access.py`: then each asks for a fresh code from the authenticator app, good for five minutes of such actions, so a session left open in a browser can't do them alone. Every run records the account that started it, commits from the editor are authored by it (`<name> <name@nixlab-ui>`), and releases and selections say who made them.

Admins also have an **Accounts** tab on the Admin page: change roles, delete accounts, end sessions, and add accounts, whose authenticator app is enrolled there (a code from it is checked before the account is saved). Each change asks for a fresh code of the admin's own. The last admin can't be deleted or demoted, and an account's sessions end when it's deleted or its role changes. Resetting a password or a lost app stays a job for `./ui.sh user reset` on the machine.

Adding an account shows a QR code when `qrencode` is installed, and always the secret and `otpauth://` link to type into the app. It asks for a code from the app before saving anything, so an enrolment that didn't work leaves no account. Passwords are at least 12 characters.

## Releases

When the network folder is a git repository of its own, deploys use a **release** of it, not the branch you edit ([docs/plans/HOME-CORE.md](../docs/plans/HOME-CORE.md), 3.4). The **Releases** page:

- **makes one** from the branch's head: everything must be committed, and every file as committed must pass the checks. It's an annotated tag named by date and counter (`2026-12-12.1`), with a code name you type or one made up Docker-style (`eager_turing`), your notes, who made it and the code's commit. The tag is pushed.
- **lists them**, after fetching new tags. Each tag's commit is recorded the first time it's seen (`ui-state/releases.json`); a tag that later names another commit, here or on the remote, is marked and can't be selected.
- **selects one**: first its checks against today's code, its diff from the selected release, whether it's a rollback, and which hosts it lacks. Then it's checked out read-only in `releases/<tag>/`, and `releases/selected` points at it.

"Release and select" does both in one go.

Runs started here then read the selected release's own checkout, so selecting another release during a run doesn't change the files it reads, and they're refused while nothing is selected. Building a template reads no network files and isn't affected. Each run records the release, its commit and the code's commit, and warns when the code has changed since the release was made. A network folder that isn't a repository of its own (`networks/` on a workstation, today) is read directly, as before.

On the UI machine, `nixlab-ui release list`, `nixlab-ui release make [--code-name <name>] [--notes <text>] [--select] [--by <account>]` and `nixlab-ui release select <tag>` do the same from a terminal, as the service's user. `./install-home-core.sh` makes the first release this way.

`nixlab-ui remote gitea [--host home.gitea] [--repo networks]` makes gitea on home the network repository's remote ([docs/plans/HOME-CORE.md](../docs/plans/HOME-CORE.md), 3.2), each part only when it's missing:
- a private repository owned by gitea's admin, whose login comes from gitea's secrets;
- an SSH key for `nixlab`, added there as a deploy key with write access;
- trust in gitea's SSH host key through home's SSH host CA;
- the remote `origin`.

It then pushes the branch and the release tags. The UI pushes there afterwards, as for any remote. `./install-home-core.sh` runs it after deploying gitea.

## Remote

Admins choose the remote on the Admin page's **Repository** tab (`#/admin/repository`, linked from the repository status on the Networks page), which shows everyone the repository's state. It shows the remote now and this machine's public key, and changes it, after a fresh code, to one of:
- **gitea on home**, as `nixlab-ui remote gitea` does, with the host and repository name to use;
- **another address**: SSH (`user@host:path` or `ssh://`) with this machine's key added there, or HTTPS. Plain `http://`, a login in the address and local paths are refused. The address is fetched, then synced as **Sync** does: fast-forwarded or pushed, never merged, with each side's commits listed when both have some. The release tags are then pushed. A new SSH host's key is accepted on first contact;
- **none**: the remote is removed here, and nothing is deleted on it.

The remote is always `origin`. Each change is logged to `ui-state/remote.log` with the account and the address.

`nixlab-ui playbook playbooks/<file>.yaml [-e ...]` runs a playbook there the way the UI's runs do (as `nixlab`, from the checkout, with `proxmox/.env` and the network repository), without a record in Runs: for a terminal, `./install-home-core.sh`'s deploys and the migration's checks.

## Runs

A run started from a page opens in the **run console**, a drawer at the bottom of every page with a tab per run. It shows the command, the hosts, the release and the elapsed time, a **Stop** button, PLAY RECAP as a row per host (a click shows only that host's lines), and the output coloured by Ansible's result, which can be followed, searched, copied and downloaded. Hosts a run works on pulse on the topology, then turn green or red. The run page (`#/runs/<id>`) adds the task grid.

The Admin page's **Tests** tab, for operators, runs the network files' checks (`validate`), the unit tests (`scripts/run-tests.sh`) an evaluation of `flake.nix` (`scripts/check-flake.sh`, which needs Nix and the installer's key from `proxmox/.env`), and an evaluation of a stub host of every type against each template's nixpkgs (`scripts/check-eval.sh`, which needs Nix), as ordinary runs, with their history.

The server starts `ansible-playbook` from the repository root with `proxmox/.env` sourced, exactly as you would in a terminal, and the result is the same. Each run is kept in `ui-runs/<time>-<action>-<id>/` (gitignored, newest 100): `run.json`, `output.log`, and `events.jsonl`, which `plugins/callback/nixlab_events.py` writes. Nothing secret is stored there.

Runs take the same locks as runs from a terminal (`plugins/callback/nixlab_lock.py`): one run at a time per network, and none while the template is being built. A busy network says what holds it, whether that's a run here or in a terminal.

Cancel sends Ctrl-C (SIGINT) to the run, then stops it harder if it hasn't ended after 20 seconds. Stopping `ui.sh` stops its runs the same way. A cancelled deploy may leave hosts half-changed; deploying again converges them.

## Running it

```bash
uv pip install --python .venv/bin/python -r requirements.txt   # once
./ui.sh                                                        # or ./ui.sh --port 8480
```

It prints the URL, `http://127.0.0.1:8470/`. Log in there with one of the UI's [accounts](#accounts): its password and a code from its authenticator app. When there are none yet, `./ui.sh` offers to make one first. A session ends after 12 hours without use, after 7 days in any case, on **Log out**, or when the server restarts (sessions are only kept in memory). After three failed logins in a row, for one account or from one address, each try waits longer (1 second, then 2, 4, … up to 15 minutes); every attempt is written to `ui-state/logins.log`, without the password or code.

To answer browsers on other machines, as on the UI machine ([HOME-CORE.md](../docs/plans/HOME-CORE.md), 2.2), the server needs a certificate: `python -m ui.server --listen <its address> --port 443 --name nixlab.home.arpa --name <its address> --tls-cert cert.pem --tls-key key.pem` (or `NIXLAB_UI_LISTEN`, `NIXLAB_UI_PORT`, `NIXLAB_UI_NAMES`, `NIXLAB_UI_TLS_CERT`, `NIXLAB_UI_TLS_KEY`). It refuses to listen beyond this machine without one. Over HTTPS it answers only to those names, its cookie is `Secure`, and it sends `Strict-Transport-Security`. `--local-port 8470` (`NIXLAB_UI_LOCAL_PORT`) adds plain HTTP on 127.0.0.1, answering only to `127.0.0.1:8470` and `localhost:8470`, for an SSH tunnel. Until the certificate's files exist only that local port is served; HTTPS starts once they do, and replaced files are loaded for new connections without a restart. Every response forbids framing by other sites.

`ui.sh` builds the front end first when `ui/web/dist/` is missing or older than its sources: with npm if it's installed, otherwise in a `node` container. The server runs from `.venv`, from the repository root.

### On the UI machine

The UI machine ([docs/plans/HOME-CORE.md](../docs/plans/HOME-CORE.md), section 2) is a NixOS VM of its own, `nixlab`, set up from a workstation by `playbooks/ui-host.yaml` with the settings in [ui-host/settings.yaml](../ui-host/settings.yaml). It isn't in any network file, so no network's deploy or destroy touches it. A fresh install makes it with `./install-home-core.sh`; an install made before the core moves to it with [docs/MIGRATING-TO-HOME-CORE.md](../docs/MIGRATING-TO-HOME-CORE.md).

```bash
source proxmox/.env
ansible-playbook playbooks/ui-host.yaml -e ui_host_check_only=true   # checks only
ansible-playbook playbooks/ui-host.yaml                              # creates or updates it
```

It makes the VM (a full, untagged clone of the template), installs its NixOS configuration ([ui-host/configuration.nix.j2](../ui-host/configuration.nix.j2)), and then installs what the UI runs from in `/var/lib/nixlab`, as user `nixlab`:

- **every time**, the committed code (HEAD of this checkout, which must have no uncommitted changes to tracked files) in `nixos/`, the virtualenv in `venv/` when `requirements.txt` changed, the front end, built there with Node, and a restart of the `nixlab-ui` service;
- **the first time only**, the network repository in `networks/` and the bootstrap set. After that the UI machine's copies are the real ones and are never replaced.
  - **The network repository** comes from `networks_from`. A git repository (a clone's folder, or a URL, which is cloned on the workstation with its credentials) is installed with its branch, tags and remote. It must have no uncommitted changes. A plain folder, even one inside another repository such as a code checkout's `networks/`, has its `*.yaml` files made the first commit.
  - **The bootstrap set** comes from the folder `bootstrap_from` names: `proxmox/.env` and `secrets/`. The key files `.env` names are copied to `keys/`, and the copy names them there. An unpacked **Download backup** works as that folder: its `.env` names the old machine's `keys/`, which are read from the backup's `keys/`, and its accounts (`ui/users.json`) are installed when the machine has none.

The server runs with the machine's own Nix for `bootstrap.sh` (`NIXLAB_NATIVE_NIX=1`).

**HTTPS** (roadmap S9.2). When home's OpenBao keeps the UI's intermediate, `pki-nixlab/` (S9.1), the UI serves HTTPS on its address, port 443, as `nixlab.home.arpa` and the address itself. Browsers trust it once they trust home's root, `secrets/home/openbao-pki-root.crt`. The name needs a DNS record on the home router, made by hand. The certificate comes from `nixlab-ui-cert` (`ui/server/tlscert.py`), a daily timer:
- It renews the UI's token, `secrets/home/openbao-nixlab-ui-pki-token` in the checkout. The token comes with the bootstrap set and may only ask `pki-nixlab/issue/ui` for a certificate.
- It keeps the certificate while it is for those names, chains to the root and has more than 30 days left. Otherwise it gets a new one, into `/var/lib/nixlab/tls/`.

`ui-host.yaml` runs it once after installing. `journalctl -u nixlab-ui-cert` says what it did; without the token it says so, and the UI stays local.

**The SSH tunnel** works throughout, without TLS or the DNS name: `ssh -L 8470:127.0.0.1:8470 admin@<its address>`, then `http://127.0.0.1:8470/`. Accounts are made there with `nixlab-ui user add <name> --role admin`, kept in `/var/lib/nixlab/ui/users.json`.

The project's Docker image is now only the `nix` stage that `bootstrap.sh` builds the ISO in on a workstation without Nix.

## Access

The server runs playbooks with the Proxmox token, so it only accepts:

- connections to `127.0.0.1`, unless it's given a certificate and told to listen further (above), as on the UI machine;
- requests whose `Host` is one of its names (`127.0.0.1:<port>`, `localhost:<port>`, and the names it was given), so a website can't reach it by pointing its own name at your machine (DNS rebinding);
- under `/api/`, requests with a session from logging in (except the login itself), from an account whose role allows the request ([Accounts](#accounts));
- for anything but `GET` and `HEAD`, an `Origin` that is the server's own, so another site's page can't send it requests (CSRF).

## Layout

| Path | What |
|---|---|
| `server/` | Python: the FastAPI app (`app.py`), sessions, roles and the access rules (`access.py`), accounts and `./ui.sh user` (`users.py`, `totp.py`), the network files and their diagrams (`networks.py`, which imports `plugins/filter/network_config.py` and `network_diagram.py`), the network repository and its releases (`repo.py`, `releases.py`), reading Proxmox (`proxmox.py`), OpenBao's state and unsealing (`openbao.py`), SSH certificates (`sshcert.py`), the UI machine's own TLS certificate (`tlscert.py`), runs (`runs.py`), lock status (`locks.py`), the Templates page (`template.py`) and editing files (`editor.py`) |
| `web/` | React and TypeScript, built with Vite into `web/dist/`. The topology is drawn as SVG from `network_diagram_model` in `src/diagram/` (d3 for zoom and pan): `NetworkGraph.tsx` draws it, from pure modules with their own tests: `card.ts` (what a card shows, by level), `layout.ts` (boxes, ports and buses), `route.ts` (the traces' lanes and corners), `traces.ts` (edges as traces), `labels.ts` (where labels go), `measure.ts` (text widths in the map's fonts), `icons.ts` (with `icons/` and its `NOTICE`) and `panels.ts`. With the host panel, the palette and drag and drop; forms are `src/forms.tsx`, drafts `src/draft.tsx`, the review drawer `src/Review.tsx`, the run console `src/RunConsole.tsx` and the theme switch `src/Theme.tsx`. The map's fonts, Fira Sans and Fira Code, are in `public/fonts/` with their licences |
| `../ui.sh` | Builds the front end if needed and starts the server |
| `../tests/test_ui_*.py`, `../tests/test_run_lock.py` | The server's and the locks' tests, run with the others: `.venv/bin/python -m unittest discover -s tests`. Runs are tested with throwaway playbooks on localhost |

## Working on the front end

With the server running (`./ui.sh`), start Vite's dev server, which reloads on every change and passes `/api` to the server:

```bash
cd ui/web
npm install
npm run dev            # http://127.0.0.1:5173/
```

Log in on the dev server's page as usual: the proxy passes the login to the server, and the session cookie works for both. Without npm installed, run the same commands in the `node:22` image, as `ui.sh` does.

`npm run typecheck` checks the TypeScript; `npm test` runs the unit tests (Vitest, the `*.test.ts` files beside the code); `npm run build` checks the colours' contrast in both modes (`scripts/contrast.mjs`), then the TypeScript, and builds.
