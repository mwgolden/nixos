# Plan: a web front end

A web app in `ui/` that does what the CLI does today: build the template, describe networks, validate them, deploy and destroy them, and watch the runs. It runs on your workstation, either from the repository's `.venv` or from a Docker image that carries the whole toolchain, Nix included, so the template can be built from inside the container too.

The app is a front end over the repository, not a second system. The files in `networks/` stay the source of truth, the playbooks do all the work, and the rules for a valid network stay in `plugins/filter/`. Anything the app does can also be done with `ansible-playbook` and a text editor, with the same result, and the CLI keeps working unchanged.

This replaces an earlier plan for an Electron app. A web app needs no packaging, its backend can be Python and import the filters directly, and runs keep going when the browser tab is closed.

## Progress

- **Step 1, skeleton: done.** `ui/server` (FastAPI) with `GET /api/networks`, `GET /api/networks/{name}` and `POST /api/validate`, and the access rules in 2.2; `ui/web` (Vite 8, React 19, TypeScript 7) listing the networks with their checks, and a page per network with its hosts and file; `./ui.sh` for running it locally; `tests/test_ui_server.py`. Validation messages are grouped by the network they name; mapping them to YAML paths for the editor waits for step 7.
  - npm isn't installed on this workstation, so `ui.sh` builds the front end in a `node:22` container when it can't find npm.
- **Step 2, read-only network view: done.** `network_diagram_model()` in `plugins/filter/network_diagram.py` returns the groups, nodes and edges as data, and the Mermaid flowchart is now drawn from it (the Markdown output is unchanged). `GET /api/networks/{name}/diagram` returns the model and each host's state, and `GET /api/proxmox` whether Proxmox can be read; the server reads the node's VM list (one GET, kept for 15 seconds) with the playbooks' settings and `PROXMOX_TOKEN_SECRET` from the environment or `proxmox/.env`. The network page draws the topology with React Flow 13 in a fixed layout, colours hosts by state (running, stopped, not deployed), and lists hosts and connections.
- **Step 3, runs and locks: done.** The lock callback (`plugins/callback/nixlab_lock.py`), `playbooks/tasks/lock.yml`, and `nixlab_lock` on the first play of every playbook in 2.4 and on a new first play of `proxmox/bootstrap.yaml`; terminal runs are locked from here on. The events callback (`plugins/callback/nixlab_events.py`) and the run manager (`ui/server/runs.py`) replace ansible-runner, which would have written the Proxmox token to disk (2.3). The app has an Actions panel per network and per host, typed confirmation for destroys, a run view with a live task grid, output, cancel and run again, and a history. Tested with throwaway playbooks; the only real playbook run from the app so far is `validate-network.yaml`.
- **Step 4, Docker: done.** The multi-stage `Dockerfile` (`nix`, `web`, final), `requirements.txt` with the pinned libraries, `.dockerignore`, Nix's settings in `/etc/nix/nix.conf`, and `./ui.sh --docker` with the mounts in 3.2. Checked in the container: Proxmox reads, a validate run, files written as your user, and a lock held on the host stopping a run in the container. The Nix store volume comes with step 5.
- **Step 5, template: done.** `scripts/build-iso`; `bootstrap.sh` with `--check` (lists every problem), `--iso-only`, the in-container mode, and the Nix store volume named after the `nix` stage, which `./ui.sh --docker` mounts too (and offers to remove older ones). The Template page shows VM 110's state, the VMs that may be linked clones, the ISOs in `build/` and the prerequisites, and builds or rebuilds the template by running `./bootstrap.sh` (2.5). Checked: `--check` on the host and in the container, and `--iso-only` in the container, which built the same ISO (same store hash) as the earlier Docker build. Not run: a template build against Proxmox; the app refuses one now, since 13 project VMs exist.
- **Step 6, schema: done.** `networks/schema/<type>.json`, one JSON Schema per host type for its `settings:`, with types, defaults and descriptions from the roles' defaults. `network_config.py` checks settings against them with a small validator (no new library for Ansible), as **warnings**, not errors: every network file is checked together, so an error in one file would stop every network's deploys. Settings the checker already validates as errors are left to it. A test keeps the schemas in step with the roles' `*_settings_defaults`. On the current files it finds one thing: `settings.publiic_ssh_port` on agent-developer's gitea host, a typo gitea ignores (left for you to fix).
- **Step 7, editor: done.** `ui/server/editor.py` makes changes (set, delete, append at a path) with ruamel.yaml in round-trip mode, and keeps every stretch of the original that ruamel only reformatted (trailing spaces, blank lines at the top, a flow-style list over several lines), so an unchanged file round-trips byte for byte and a change touches only its lines. `POST /api/networks/{name}/preview` returns the new text, its checks and its diff from the file on disk, writing nothing; `PUT /api/networks/{name}` saves, refused if the file changed on disk since it was opened, while a run holds the network, or if any file would have errors (every deploy checks them all). The editor page has a Form tab (the network's addresses, each host's common fields and its type's settings from the schema, add and remove host) and a YAML tab for the rest (DHCP, DMZ, VPN, security, `expose:`, `proxy:`, `reach:`, and settings that are mappings or lists of them), with the checks and the diff as you go. New network files are made by copying one, as before.
- **Step 8, docs: done.** A Web UI section in the README, `ui/README.md` (running it locally and in Docker, access, runs), and the lock and template changes in the README's deploy and template sections.

## 1. What the app does

| Section | What it shows and does |
|---|---|
| **Template** | Prerequisites (the same checks as `bootstrap.sh`), the state of VM 110 (missing, a VM, or a template) and which installer ISO built it. Builds the template, or rebuilds it with `--force`. |
| **Networks** | One entry per file in `networks/`: its topology, its hosts and whether each is deployed, and its validation result. |
| **Network editor** | Forms for the network and each host type, and a raw YAML tab. Validates as you type. Shows the YAML diff before saving. |
| **Runs** | Validate, verify, deploy a network or a host, destroy a host or a network (and its bridges), redraw diagrams. Live progress for each host and task, a cancel button, the full log, and a history of past runs. |
| **Settings** | Whether it's running locally or in Docker, and whether `proxmox/.env`, the SSH keys, the Python environment and Nix are present. Secret values are never shown. |

Destructive actions (destroy, template rebuild) need the name typed to confirm, as GitHub does for deleting a repository.

## 2. Architecture

```text
ui/
  server/          Python: FastAPI app, run manager, YAML editing, auth
  web/             React + TypeScript, built with Vite into ui/web/dist/
ui.sh              starts the app, locally or with --docker
scripts/build-iso  the Nix build of the installer ISO, shared by bootstrap.sh
```

### 2.1 Server and browser

- The server is a FastAPI app started with uvicorn, from the repository root so `ansible.cfg` is used. It serves the built front end from `ui/web/dist/` and an API under `/api`.
- It imports `plugins/filter/network_config.py` directly for loading, normalizing and validating networks, and for the diagram model. So the app and Ansible can never disagree about what's valid, and nothing is ported to TypeScript.
- The browser only ever talks to the API. Run events reach it over Server-Sent Events.
- It loads `proxmox/.env` into the environment of the runs it starts.
- During development, Vite's dev server serves the front end and proxies `/api` to the server.

| Endpoint | Does |
|---|---|
| `GET /api/networks` | Every network file, normalized, with its validation errors |
| `POST /api/validate` | Errors and warnings for a saved file or for unsaved text, each with its YAML path so the editor can mark the field |
| `GET /api/networks/{name}/diagram` | The model `network_diagram.py` draws from (nodes, zones, edges) |
| `PUT /api/networks/{name}` | Save, from field changes or full text (2.7) |
| `GET /api/template` | Prerequisites and the state of VM 110 |
| `POST /api/runs`, `POST /api/runs/{id}/cancel` | Start a run, cancel it |
| `GET /api/runs`, `GET /api/runs/{id}`, `GET /api/runs/{id}/stream` | History, one run, and its output and events as Server-Sent Events |
| `GET /api/locks` | Which networks are busy, and with what |
| `GET /api/settings` | What's present, never what's in it |

Validation against Proxmox (VM IDs in use, bridges) is slower and needs the API, so it runs only when asked, or before a deploy.

### 2.2 Access

The server holds the Proxmox token, which is close to root on Proxmox, so:

- It listens on `127.0.0.1` only. There's no option to listen elsewhere in the first version.
- At startup it makes a random token and prints the URL with it, as Jupyter does (`http://127.0.0.1:8470/?token=…`). The first visit swaps the token for a cookie (`HttpOnly`, `SameSite=Strict`). Every API call needs the cookie.
- It rejects requests whose `Host` isn't `127.0.0.1` or `localhost` with its port (DNS rebinding), and changing requests whose `Origin` isn't the app's own (CSRF).

### 2.3 Running playbooks

The server starts `ansible-playbook` itself, from the repository root, with `proxmox/.env` sourced into its environment the way the README's `source proxmox/.env` does. Only a fixed list of actions can be run (validate, redraw diagrams, verify, deploy a network or a host, destroy a host or a network), each with its arguments checked; destroys need the name typed, and the server checks it too.

A second callback plugin, `plugins/callback/nixlab_events.py`, writes one JSON line per play, task and host result (started, ok, changed, failed, skipped, unreachable) to the file named by `NIXLAB_EVENTS_FILE`, and does nothing when that isn't set, so terminal runs are unaffected. The server streams those lines and the output to the browser, and the run view draws them as a grid of tasks and hosts that updates live.

(The first version of this plan used ansible-runner. It writes the run's whole environment, Proxmox token included, to `artifacts/<id>/command`, against 2.8, so it was dropped for the callback above.)

Each run is saved under `ui-runs/<timestamp>-<action>-<id>/`: `run.json` (what was run, its status and exit code), `output.log` and `events.jsonl`. Nothing secret is written there. It's gitignored, and the newest 100 runs are kept. A run still marked as running when the server starts was cut off by a server stop, and is shown as interrupted.

Cancel sends SIGINT to the run's process group, as Ctrl-C does, then SIGTERM after 20 seconds and SIGKILL 10 seconds later. Ansible can't promise where a cancelled run stops, so the run view says so, and offers to run the same deploy again, which converges. Stopping the server stops its runs the same way.

Only one run at a time per network, and none during a template build. The playbooks enforce that themselves (2.4), so it holds the same way for runs from the app and from a terminal. Before offering a run, the server checks the locks and shows what holds them.

### 2.4 Run locks

The rule: **one run at a time per network, and the template build excludes every run**, because deploys clone VM 110. Today nothing stops two terminals from deploying the same network at once. The playbooks themselves take the locks, so the app and the CLI are held to the same rule, and `ansible-playbook` on its own is safe too.

**The locks are `flock` locks on files in `.locks/`** (gitignored): `.locks/<network>.lock` and `.locks/template.lock`.

| Playbook | Takes |
|---|---|
| `deploy-network`, `deploy-host`, `destroy-network`, `destroy-host`, `verify-network`, `openbao-backup`, `postgres-users` | `<network>.lock` exclusive, `template.lock` shared |
| `proxmox/bootstrap.yaml` | `template.lock` exclusive |
| `validate-network`, `diagram-network` | nothing: they change no VMs |

The kernel drops a `flock` lock when its process ends, however it ends (Ctrl-C, a crash, `kill -9`, a stopped container), so a lock can't be left stale. The repository is bind-mounted into the container, so a run in the container and a run on the host lock the same files. That needs a local filesystem for the checkout. `/mnt/projects` is ext4, which is fine; over NFS, `flock` would need checking first.

**How a playbook holds a lock for its whole run.** A task can't do it: each task runs in its own short-lived process. So the lock is taken by a **callback plugin**, `plugins/callback/nixlab_lock.py`, which runs inside the `ansible-playbook` process for the whole run:

1. Each play declares what it needs as a play variable: `nixlab_lock: network` or `nixlab_lock: template`. Plays without it take nothing.
2. When a play starts, the callback reads that variable and `-e network`, and tries the locks without waiting.
   - If it gets them, it writes who holds them into the lock file: process ID, playbook, network, start time, and whether the run came from the app or a terminal.
   - If not, it reads the holder from the file.
   It writes what happened to `.locks/run-<id>.json`, where `<id>` is a random run ID it also puts in its environment as `NIXLAB_RUN_ID`. Task processes are forked from `ansible-playbook`, so they inherit it.
3. The first task of each locking play, from a shared `playbooks/tasks/lock.yml`, reads that file (`lookup('env', 'NIXLAB_RUN_ID')`) and fails if the locks weren't taken: "lab is being deployed by deploy-network.yaml, started 14:02 from the app (pid 4121)." A callback can't fail a play itself, since Ansible only warns about callback errors, so the task is what stops the run.
4. If the run file is missing, the callback didn't load, and the task fails too, saying so. The lock fails closed.
5. When the playbook ends, the callback removes its run file. The locks go when the process does.

`deploy-host.yaml` moving a host between networks also changes the network it leaves. That network is only found partway through the run, from the VM's Proxmox notes, so it isn't locked. Moves are rare; the plan accepts this for now and the docs say so.

**Getting out of it.** `-e nixlab_lock=false` skips the locks, for when you're sure. The failure message names it.

**Loading the plugin.** `ansible.cfg` gets `callback_plugins = plugins/callback`, and the plugin sets `CALLBACK_NEEDS_ENABLED = False`, so it loads without being listed in `callbacks_enabled`, next to whatever stdout callback is in use. The server also names the folder in `ANSIBLE_CALLBACK_PLUGINS` when it starts a run, in case that variable is set in its environment and would override `ansible.cfg`.

Only the first play of each playbook declares `nixlab_lock`, with `tasks/lock.yml` as its first task; the locks then last until the process ends. `proxmox/bootstrap.yaml` gets a first play of its own that takes the template lock. Each run also holds a lock on its own `run-<id>.json`, which tells a live run's file from one left by a crash: a file nobody holds is removed when found.

Checking a lock from the app means taking it for a moment. A playbook starting in that same instant would be refused and could simply be run again; the app checks only when a page loads.

**In the app.** Before enabling the run buttons, the server tries each lock without waiting (and releases it straight away), and shows the holder of any it can't get, whether that's a run in the app or a terminal. Starting a run doesn't take a lock in the server: the playbook takes it, so there's one mechanism and the server can't hold a lock after its run has gone.

### 2.5 Building the template

`bootstrap.sh` does two kinds of work: Nix builds the ISO, then Ansible builds the template. For the app to report each step, the script gets two new flags, and its default behaviour stays the same:

- `--check` runs only the prerequisite checks and exits. The Template page shows their result, so the checks live in one place.
- `--iso-only` stops after building the ISO and prints its path on the last line.

The app runs `./bootstrap.sh` itself (with `--force` for a rebuild, after the template's name is typed), as a run like any other: its output is the run's output, and `proxmox/bootstrap.yaml`'s events reach the task grid through `NIXLAB_EVENTS_FILE`, which it inherits. That keeps one way of building the template. The Template page shows `--check`'s result. `--iso-only` is for building an ISO without touching Proxmox.

Proxmox doesn't record which ISO built VM 110, and putting it in the template's notes would be copied into every clone's, which deploys read. So the page lists the ISOs in `build/` instead, newest first.

How the ISO gets built depends on where the script runs; section 3.3 covers the container.

**Linked clones.** `proxmox_vm_full_clone` defaults to `false`, so deployed VMs are linked clones of VM 110, and Proxmox won't delete a template whose disk they still use. Before a rebuild, the app lists the VMs that are or may be cloned from 110, read fresh from Proxmox. If there are any, it says the rebuild will fail until they are destroyed (or redeployed as full clones), and doesn't start.

On storage such as ZFS or a directory, a linked clone's disk is named after the template's (`base-110-disk-0/vm-301-disk-0`). On LVM-thin (`local-lvm`, as here) it's a thin snapshot named like any other disk, and neither the VM's configuration nor the storage listing says what it was cloned from. So every VM tagged `nixlab` counts as a possible linked clone. A rebuild from the app then needs every project VM gone; `./bootstrap.sh --force` in a terminal is still there for someone who knows theirs are full clones.

### 2.6 Topology view

The topology is drawn with React Flow from the diagram model: the upstream network, the router, LAN and DMZ groups, and the edges for port forwards, published routes and outbound NAT. Hosts are coloured by state (deployed, missing, failed in the last run). Clicking a host opens it in the editor. The Mermaid files in `docs/network-diagrams/` are still written by the playbooks, as today.

### 2.7 Editing YAML

Network files carry comments that matter, so edits are made on the server with **ruamel.yaml** in round-trip mode, which keeps comments, key order and formatting. The forms send field changes (a YAML path and a value). The raw YAML tab sends the whole text. Either way the server answers with the new text, its validation result and the diff, and writes the file only when the save is confirmed. A save is refused if the file changed on disk since it was opened, while a run holds the network, or if any network file would have errors.

The forms need to know each host type's settings. Today those are only described in the roles' defaults. Step 6 writes them down as a JSON Schema in `networks/schema/`, which the forms read and `network_config.py` also checks against, so the CLI gets the same checks (as warnings: see Progress).

### 2.8 Secrets

`proxmox/.env`, `secrets/` and the private keys stay on the server. The API only ever says whether each is present. Files such as `secrets/<network>/openbao-init.json` are never read by the app at all, except to say whether they exist.

## 3. Running it

`ui.sh` starts the app either way and prints the URL with its token.

### 3.1 Locally

```bash
./ui.sh
```

It needs, as the CLI does: `.venv` with Ansible and the collections, now also with `fastapi`, `uvicorn` and `ruamel.yaml`; `proxmox/.env`; the SSH keys; and Docker, only for building the template. It also needs Node, only to build the front end: `ui.sh` runs `npm ci && npm run build` in `ui/web/` when `ui/web/dist/` is missing or older than its sources.

The server and the checkout are always the same commit, so there's no version handshake.

### 3.2 In Docker

```bash
./ui.sh --docker
```

This needs only Docker, `proxmox/.env` and the SSH keys on the workstation. `ui.sh` builds the image (cached, so quick after the first time) and runs the server in it in the foreground. Stopping it (Ctrl-C) stops the app and any run in progress.

**One image.** The current `Dockerfile` becomes a multi-stage build, and stays the image `bootstrap.sh` and `start_container.sh` use:

| Stage | Contents |
|---|---|
| `nix` | Debian, the build user, single-user Nix and `nixos-rebuild`, as today |
| `web` | `node`, builds `ui/web/` into `dist/` |
| final (from `nix`) | Python 3.13 (from uv) with the pinned libraries in `requirements.txt` (Ansible, whose package includes the collections, the Proxmox modules' libraries and the server's), `openssh-client`, and the built front end |

Python and its libraries live in `/opt/venv`, so nothing depends on the checkout's `.venv`, which was built for the host. Debian 12's Python 3.11 is older than ansible-core 2.21 supports, so uv installs 3.13 instead, which keeps the base image as it is. A `.dockerignore` sends only the files the build needs, so `secrets/`, keys and ISOs no longer go to the Docker daemon. The image sets `NIXLAB_IN_CONTAINER=1`; `bootstrap.sh` and the server use it to ignore the checkout's `.venv`, whose shebangs point at host paths.

**Same paths inside and out.** `ui.sh` runs the container so that every path in `proxmox/.env`, in run logs and in Ansible's output means the same thing on both sides:

- The repository is bind-mounted at its own path, read-write, and is the working directory. `networks/`, `secrets/`, `build/` and `ui-runs/` are the files on your disk, and git stays on the host.
- The container runs as your UID and GID, so the files it writes are yours.
- `HOME` is your home directory's path, on a scratch filesystem (tmpfs) owned by you, and `~/.ssh` is mounted there read-write. Deploys update `known_hosts` from localhost tasks, and with OpenBao certificates SSH also needs `~/.ssh/nixlab/*-cert.pub` and the `~/.ssh/config` blocks from `scripts/ssh-cert`. Because `HOME` moves, Nix's settings go in `/etc/nix/nix.conf`, not the build user's `~/.config`.
- Each of the four key files named in `proxmox/.env` that isn't under `~/.ssh` is mounted read-only at its own path. `proxmox/.env` comes with the repository.
- If `SSH_AUTH_SOCK` is set, the agent's socket is mounted and passed through, for keys with a passphrase.

**Networking.** The container uses `--network host`. It must reach the Proxmox API and every router's `wan_ip` (the ProxyCommand jumps go through it), `network_verify` resolves home names "on this machine", and the server's `127.0.0.1` is then the workstation's. No Docker socket is mounted.

Settings in `~/.ssh/config` that name host-only things (an `IdentityAgent` socket, a `ProxyCommand` binary) won't work in the container. The Settings page runs `ssh -G` against each router and warns about such entries.

### 3.3 Building the template in the container

The ISO is built by Nix inside the same container, without starting another one.

- The Nix commands `bootstrap.sh` passes to `docker run` today move into `scripts/build-iso`, which builds the ISO, copies it to `build/` under its store-hash name and prints the name. With `NIXLAB_IN_CONTAINER` set, `bootstrap.sh` runs it directly. Without, it runs it in the image as now (`docker run … nixos-lab scripts/build-iso`).
- In the container, `--check` looks for `nix` instead of `docker` and the Docker daemon. The other checks (variables, key files, Python libraries, collections) are the same.
- **The Nix store volume.** `/nix` holds the Nix install as well as the store, so it's tied to the image that installed it. Today the volume is named after the whole image's ID. It's named after the `nix` stage's ID instead (`docker build --target nix`), so a change to the Python libraries or the front end doesn't throw away the store. `ui.sh --docker` mounts the same volume as `bootstrap.sh`, so a store built either way is reused by both. An empty named volume is filled from the image the first time it's mounted, which is what installs Nix into it.
- After a rebuild of the `nix` stage, `ui.sh` lists the `nixos-lab-nix-*` volumes that no longer match and offers to remove them.
- The ISO lands in `build/` on the mounted repository. The Ansible half then runs in the container like any other playbook, and uploads it from there.

`./bootstrap.sh` also works from a shell in the container (`start_container.sh`, or `docker exec` into the running app), the same way.

## 4. Steps

Each step ends usable.

1. **Skeleton.** `ui/server` with the networks and validate endpoints and the access rules in 2.2; `ui/web` with Vite, React and TypeScript; `./ui.sh` (local). Server tests in `tests/`. The app lists networks and shows their validation results.
2. **Read-only network view.** The diagram endpoint, the topology view, the host table, deployed state from Proxmox.
3. **Runs and locks.** The lock callback, `playbooks/tasks/lock.yml` and the `nixlab_lock` play variables (2.4), with tests, so CLI runs are locked from this step on. The events callback, the run manager, the run view, cancel, history, the lock status in the app. Validate, verify, deploy, destroy (with typed confirmation), and redraw diagrams.
4. **Docker.** The multi-stage `Dockerfile`, `/etc/nix/nix.conf`, `ui.sh --docker` with the mounts in 3.2. Steps 1 to 3 work in the container.
5. **Template.** `scripts/build-iso`, `bootstrap.sh --check` and `--iso-only`, the in-container mode and the stage-keyed volume, the Template page, the linked-clone check, build and rebuild. Works locally and in the container.
6. **Schema.** `networks/schema/` and the check in `network_config.py`.
7. **Editor.** Forms from the schema, the raw YAML tab, validation as you type, diff before saving.
8. **Docs.** A README section on both ways of running the app.

## 5. Repository changes outside `ui/`

- `ui.sh`, new.
- `plugins/callback/nixlab_lock.py` and `playbooks/tasks/lock.yml`, new, with tests; a `nixlab_lock` play variable and the lock task in each playbook in 2.4; `callback_plugins` in `ansible.cfg`.
- `scripts/build-iso`, new, taken from `bootstrap.sh`.
- `bootstrap.sh`: `--check`, `--iso-only`, the in-container mode, and the volume named after the `nix` stage.
- `Dockerfile`: the stages in 3.2, and Nix's settings in `/etc/nix/nix.conf`. `start_container.sh` keeps working with it.
- `.gitignore`: `ui-runs/`, `.locks/` and `ui/web/node_modules/`. `ui/web/dist/` is already covered by the Python rule for `dist/`. The same rules ignore `lib/` and `build/` at any depth, which would hide `ui/web/src/lib/` if it existed: either avoid that name or add `!ui/web/src/lib/`.
- The README's install commands add `fastapi`, `uvicorn` and `ruamel.yaml`.
- `networks/schema/` and a check in `network_config.py` (step 6).

## 6. Decisions

How each was settled while building it:

1. **Commit from the app?** No. A saved file shows as changed in git, and the editor says to commit it.
2. **Versions.** FastAPI 0.165, React 19, Vite 8, TypeScript 7, React Flow 13 and npm (in a `node:22` container when npm isn't installed). The host's Node 20.19 is enough for Vite. Python libraries are pinned in `requirements.txt`.
3. **Run history retention.** The newest 100 runs, older ones deleted when the server starts.
4. **What the container sees of `~/.ssh`.** The whole directory, read-write, so certificates and `known_hosts` are shared with the CLI.
5. **Base image.** Still open. The image stays on Debian 12, with Python 3.13 from uv for Ansible, so moving to Debian 13 isn't needed for this. It would match the workstation; it's a separate change.
